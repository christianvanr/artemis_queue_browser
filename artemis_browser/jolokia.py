"""Small, read-only client for the Artemis management API via Jolokia (HTTP).

Only uses non-destructive operations: reading attributes and browse().
Messages are never consumed, removed or moved.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import requests

DOMAIN = "org.apache.activemq.artemis"
TRUNCATED_RE = re.compile(r", \+ (\d+) more$")

# Java side: Message.TYPE -> name
MESSAGE_TYPES = {
    0: "DEFAULT",
    1: "OBJECT",
    2: "BYTES",
    3: "TEXT",
    4: "MAP",
    5: "STREAM",
    6: "EMBEDDED",
    7: "LARGE_EMBEDDED",
}


class JolokiaError(Exception):
    """Error while talking to Jolokia / Artemis."""


class JolokiaNotFound(JolokiaError):
    """The MBean (or, for a wildcard read, every matching MBean) does not exist."""


@dataclass
class QueueInfo:
    name: str
    address: str
    routing_type: str
    message_count: int = 0
    consumer_count: int = 0
    internal: bool = False
    mbean: str = ""


@dataclass
class MessageInfo:
    message_id: Any
    timestamp: int | None
    priority: Any
    durable: Any
    type_name: str
    body: str
    body_truncated: bool
    headers: dict[str, Any] = field(default_factory=dict)
    properties: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


def _quote(value: str) -> str:
    """JMX ObjectName-quoting."""
    out = value.replace("\\", "\\\\").replace('"', '\\"').replace("*", "\\*")
    out = out.replace("?", "\\?").replace("\n", "\\n")
    return f'"{out}"'


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        inner = value[1:-1]
        out, i = [], 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                out.append("\n" if nxt == "n" else nxt)
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return value


def parse_object_name(name: str) -> dict[str, str]:
    """Parse 'domain:k1="v1",k2=v2' into a dict (quote-aware)."""
    _, _, props = name.partition(":")
    result: dict[str, str] = {}
    key, buf, in_quote, escaped, reading_key = "", [], False, False, True
    for ch in props + ",":
        if reading_key:
            if ch == "=":
                key, buf, reading_key = "".join(buf), [], False
            else:
                buf.append(ch)
            continue
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\" and in_quote:
            buf.append(ch)
            escaped = True
        elif ch == '"':
            buf.append(ch)
            in_quote = not in_quote
        elif ch == "," and not in_quote:
            result[key] = _unquote("".join(buf))
            buf, reading_key = [], True
        else:
            buf.append(ch)
    return result


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def to_epoch_ms(value: Any) -> int | None:
    """Timestamp as epoch milliseconds. Artemis returns either a number (ms) or, in newer
    versions, an ISO-8601 string such as '2026-12-03T19:35:39+01:00'. None if unknown/zero."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) or None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(float(text)) or None
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(dt.timestamp() * 1000)


def _flatten_props(value: Any) -> dict[str, Any]:
    """Jolokia returns TabularData as a dict or a list of {key, value}."""
    out: dict[str, Any] = {}
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, dict) and "key" in v and "value" in v:
                out[str(v["key"])] = v["value"]
            else:
                out[str(k)] = v
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and "key" in item:
                out[str(item["key"])] = item.get("value")
    return out


def _decode_bytes(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        try:
            data = bytes((int(b) & 0xFF) for b in value)
        except (TypeError, ValueError):
            return str(value)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.hex(" ")
    return "" if value is None else str(value)


PROPERTY_KEYS = (
    "StringProperties",
    "BooleanProperties",
    "ByteProperties",
    "ShortProperties",
    "IntegerProperties",
    "LongProperties",
    "FloatProperties",
    "DoubleProperties",
)
BODY_KEYS = ("text", "BodyPreview")


def parse_message(raw: dict[str, Any]) -> MessageInfo:
    properties: dict[str, Any] = {}
    for key in PROPERTY_KEYS:
        if key in raw:
            properties.update(_flatten_props(raw[key]))

    if "text" in raw and raw["text"] is not None:
        body = str(raw["text"])
    else:
        body = _decode_bytes(raw.get("BodyPreview"))

    truncated = bool(TRUNCATED_RE.search(body))
    type_code = raw.get("type")
    type_name = MESSAGE_TYPES.get(_to_int(type_code, -1), str(type_code))

    headers = {
        k: v
        for k, v in raw.items()
        if k not in PROPERTY_KEYS and k not in BODY_KEYS and k != "PropertiesText"
    }
    return MessageInfo(
        message_id=raw.get("messageID"),
        timestamp=to_epoch_ms(raw.get("timestamp")),
        priority=raw.get("priority"),
        durable=raw.get("durable"),
        type_name=type_name,
        body=body,
        body_truncated=truncated,
        headers=headers,
        properties=properties,
        raw=raw,
    )


class JolokiaClient:
    def __init__(
        self,
        url: str,
        user: str | None,
        password: str | None,
        broker: str | None = None,
        verify_tls: bool = True,
        timeout: float = 15.0,
        endpoint: str = "/console/jolokia/",
    ) -> None:
        base = url.rstrip("/")
        self.endpoint = base + endpoint if "/jolokia" not in base else base + "/"
        parts = urlsplit(base)
        self.session = requests.Session()
        if user:
            self.session.auth = (user, password or "")
        self.session.verify = verify_tls
        # Artemis' jolokia-access.xml checks the Origin header.
        self.session.headers.update(
            {
                "Origin": f"{parts.scheme}://{parts.netloc}",
                "Content-Type": "application/json",
            }
        )
        self.timeout = timeout
        self._broker = broker

    # ---------------------------------------------------------------- low level
    def _post(self, payload: dict[str, Any]) -> Any:
        try:
            resp = self.session.post(self.endpoint, json=payload, timeout=self.timeout)
        except requests.exceptions.SSLError as exc:
            raise JolokiaError(f"TLS error (disable TLS verification in the profile): {exc}") from exc
        except requests.exceptions.RequestException as exc:
            raise JolokiaError(f"Cannot reach {self.endpoint}: {exc}") from exc

        if resp.status_code == 401:
            raise JolokiaError("401 Unauthorized: wrong username or password.")
        if resp.status_code == 403:
            raise JolokiaError(
                "403 Forbidden: the user lacks management permissions, or the "
                "Origin is rejected by jolokia-access.xml."
            )
        if resp.status_code != 200:
            raise JolokiaError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise JolokiaError(f"No JSON from Jolokia: {resp.text[:300]}") from exc
        if isinstance(data, dict) and data.get("status", 200) != 200:
            error = data.get("error") or f"Jolokia-status {data.get('status')}"
            if data.get("status") == 404 or "InstanceNotFoundException" in str(
                    data.get("error_type", "")):
                raise JolokiaNotFound(error)
            raise JolokiaError(error)
        return data.get("value") if isinstance(data, dict) else data

    # --------------------------------------------------------------- broker/queue
    @property
    def broker(self) -> str:
        if self._broker is None:
            self._broker = self.discover_broker()
        return self._broker

    def discover_broker(self) -> str:
        names = self._post({"type": "search", "mbean": f"{DOMAIN}:broker=*"}) or []
        for name in names:
            props = parse_object_name(name)
            if set(props) == {"broker"}:
                return props["broker"]
        raise JolokiaError(
            "No Artemis broker found via Jolokia. Set the broker name in the profile."
        )

    def queue_mbean(self, q: QueueInfo) -> str:
        if q.mbean:
            return q.mbean
        return (
            f"{DOMAIN}:broker={_quote(self.broker)},component=addresses,"
            f"address={_quote(q.address)},subcomponent=queues,"
            f"routing-type={_quote(q.routing_type.lower())},queue={_quote(q.name)}"
        )

    def list_queues(self) -> list[QueueInfo]:
        pattern = (
            f"{DOMAIN}:broker={_quote(self.broker)},component=addresses,address=*,"
            "subcomponent=queues,routing-type=*,queue=*"
        )
        value = self._read_pattern(
            {
                "type": "read",
                "mbean": pattern,
                "attribute": [
                    "MessageCount",
                    "ConsumerCount",
                    "InternalQueue",
                    "RoutingType",
                ],
                "config": {"ignoreErrors": True},
            }
        )
        queues: list[QueueInfo] = []
        for mbean, attrs in (value or {}).items():
            props = parse_object_name(mbean)
            attrs = attrs if isinstance(attrs, dict) else {}
            name = props.get("queue", "?")
            queues.append(
                QueueInfo(
                    name=name,
                    address=props.get("address", ""),
                    routing_type=str(
                        attrs.get("RoutingType") or props.get("routing-type", "")
                    ).upper(),
                    message_count=_to_int(attrs.get("MessageCount")),
                    consumer_count=_to_int(attrs.get("ConsumerCount")),
                    internal=bool(attrs.get("InternalQueue"))
                    or name.startswith("$sys")
                    or name.startswith("activemq.management")
                    or name.startswith("notif."),
                    mbean=mbean,
                )
            )
        queues.sort(key=lambda q: q.name.lower())
        return queues

    def message_count(self, q: QueueInfo) -> int:
        value = self._post(
            {"type": "read", "mbean": self.queue_mbean(q), "attribute": "MessageCount"}
        )
        return _to_int(value)

    def list_consumers(self, q: QueueInfo) -> list[dict[str, Any]]:
        """Consumers on a queue, with client ID, user, IP address and counters."""
        options = json.dumps(
            {
                "field": "queue",
                "operation": "EQUALS",
                "value": q.name,
                "sortColumn": "id",
                "sortOrder": "asc",
            }
        )
        try:
            value = self._post(
                {
                    "type": "exec",
                    "mbean": f"{DOMAIN}:broker={_quote(self.broker)}",
                    "operation": "listConsumers(java.lang.String,int,int)",
                    "arguments": [options, 1, 1000],
                }
            )
            data = json.loads(value) if isinstance(value, str) else (value or {})
            rows = data.get("data", []) if isinstance(data, dict) else data
            # Also filter on queue name ourselves, to be safe.
            return [
                r
                for r in rows
                if isinstance(r, dict) and r.get("queue", r.get("queueName", q.name)) == q.name
            ]
        except (JolokiaError, ValueError):
            # Fallback: fewer details, but also works on older brokers.
            value = self._post(
                {
                    "type": "exec",
                    "mbean": self.queue_mbean(q),
                    "operation": "listConsumersAsJSON()",
                    "arguments": [],
                }
            )
            rows = json.loads(value) if isinstance(value, str) else (value or [])
            return [r for r in rows if isinstance(r, dict)]

    def send_message(
        self,
        q: QueueInfo,
        properties: dict[str, str],
        body: str,
        durable: bool,
        user: str | None,
        password: str | None,
    ) -> Any:
        """Send a TEXT message to the queue (QueueControl.sendMessage). NOT read-only."""
        base = {"type": "exec", "mbean": self.queue_mbean(q)}
        args = [properties, 3, body, durable, user, password]
        sig = "java.util.Map,int,java.lang.String,boolean,java.lang.String,java.lang.String"
        try:
            # Newer brokers: extra 'createMessageId' flag.
            return self._post({**base, "operation": f"sendMessage({sig},boolean)",
                               "arguments": args + [True]})
        except JolokiaError as exc:
            if "operation" not in str(exc).lower():
                raise
        return self._post({**base, "operation": f"sendMessage({sig})", "arguments": args})

    # ------------------------------------------------------------ management
    # These change the broker (NOT read-only); the UI only offers them when the
    # profile allows management and always asks for confirmation.
    @property
    def broker_mbean(self) -> str:
        return f"{DOMAIN}:broker={_quote(self.broker)}"

    def _read_pattern(self, payload: dict[str, Any]) -> Any:
        """Wildcard read; no matching MBean (e.g. a broker without queues) is an empty result."""
        try:
            return self._post(payload)
        except JolokiaNotFound:
            return {}

    def _broker_exec(self, operation: str, arguments: list[Any]) -> Any:
        return self._post({"type": "exec", "mbean": self.broker_mbean,
                           "operation": operation, "arguments": arguments})

    def broker_config(self) -> dict[str, Any]:
        """Active broker configuration as exposed over JMX (read-only).

        Artemis does not publish the broker.xml file itself; this collects every attribute of
        the broker MBean plus the default address settings ('#'), which together describe the
        running configuration."""
        attrs = self._post({"type": "read", "mbean": self.broker_mbean,
                            "config": {"ignoreErrors": True}})
        result: dict[str, Any] = dict(attrs) if isinstance(attrs, dict) else {}
        try:
            result["AddressSettings(#)"] = self._broker_exec("getAddressSettingsAsJSON", ["#"])
        except JolokiaError:
            pass
        return result

    def list_addresses(self) -> list[dict[str, Any]]:
        """Addresses with routing types, queue names and message count."""
        pattern = f"{DOMAIN}:broker={_quote(self.broker)},component=addresses,address=*"
        value = self._read_pattern(
            {
                "type": "read",
                "mbean": pattern,
                "attribute": ["RoutingTypes", "QueueNames", "NumberOfMessages",
                              "Internal", "AutoCreated", "Temporary"],
                "config": {"ignoreErrors": True},
            }
        )
        result = []
        for mbean, attrs in (value or {}).items():
            props = parse_object_name(mbean)
            if set(props) != {"broker", "component", "address"}:
                continue
            attrs = attrs if isinstance(attrs, dict) else {}
            name = props["address"]
            result.append(
                {
                    "name": name,
                    "routing_types": [str(r).upper() for r in (attrs.get("RoutingTypes") or [])],
                    "queues": sorted(attrs.get("QueueNames") or []),
                    "messages": _to_int(attrs.get("NumberOfMessages")),
                    "internal": bool(attrs.get("Internal")) or name.startswith(
                        ("$sys", "activemq.management", "activemq.notifications", "notif.")),
                    "auto_created": bool(attrs.get("AutoCreated")),
                    "temporary": bool(attrs.get("Temporary")),
                }
            )
        result.sort(key=lambda a: a["name"].lower())
        return result

    def queue_flags(self, q: QueueInfo) -> dict[str, Any]:
        """Queue attributes that tell what kind of subscriber its consumers are."""
        value = self._post(
            {
                "type": "read",
                "mbean": self.queue_mbean(q),
                "attribute": ["Durable", "Temporary", "Filter", "MaxConsumers",
                              "PurgeOnNoConsumers", "RoutingType", "Address"],
                "config": {"ignoreErrors": True},
            }
        ) or {}
        return value if isinstance(value, dict) else {}

    def queue_settings(self, q: QueueInfo) -> dict[str, Any]:
        """Settings needed to create a copy of a queue (messages are not included)."""
        value = self._post(
            {
                "type": "read",
                "mbean": self.queue_mbean(q),
                "attribute": ["Filter", "Durable", "MaxConsumers", "PurgeOnNoConsumers"],
                "config": {"ignoreErrors": True},
            }
        ) or {}
        max_consumers = value.get("MaxConsumers")
        return {
            "filter": value.get("Filter") if isinstance(value.get("Filter"), str) else "",
            "durable": bool(value.get("Durable", True)),
            "max_consumers": _to_int(max_consumers, -1) if max_consumers is not None else -1,
            "purge_on_no_consumers": bool(value.get("PurgeOnNoConsumers", False)),
        }

    def queue_definitions(self) -> dict[str, dict[str, Any]]:
        """All queues with the settings needed to recreate them, keyed by queue name.

        Read-only, one request (wildcard read). Used for backup/restore."""
        pattern = (
            f"{DOMAIN}:broker={_quote(self.broker)},component=addresses,address=*,"
            "subcomponent=queues,routing-type=*,queue=*"
        )
        value = self._read_pattern(
            {
                "type": "read",
                "mbean": pattern,
                "attribute": ["RoutingType", "Filter", "Durable", "MaxConsumers",
                              "PurgeOnNoConsumers", "Temporary", "InternalQueue"],
                "config": {"ignoreErrors": True},
            }
        )
        result: dict[str, dict[str, Any]] = {}
        for mbean, attrs in (value or {}).items():
            props = parse_object_name(mbean)
            attrs = attrs if isinstance(attrs, dict) else {}
            name = props.get("queue")
            if not name:
                continue
            max_consumers = attrs.get("MaxConsumers")
            result[name] = {
                "name": name,
                "address": props.get("address", ""),
                "routing_type": str(attrs.get("RoutingType")
                                    or props.get("routing-type", "")).upper(),
                "filter": attrs.get("Filter") if isinstance(attrs.get("Filter"), str) else "",
                "durable": bool(attrs.get("Durable", True)),
                "max_consumers": _to_int(max_consumers, -1) if max_consumers is not None else -1,
                "purge_on_no_consumers": bool(attrs.get("PurgeOnNoConsumers", False)),
                "temporary": bool(attrs.get("Temporary", False)),
                "internal": bool(attrs.get("InternalQueue", False)),
            }
        return result

    def create_address(self, name: str, routing_types: list[str]) -> Any:
        return self._broker_exec("createAddress(java.lang.String,java.lang.String)",
                                 [name, ",".join(routing_types)])

    def delete_address(self, name: str, force: bool) -> Any:
        """force=True also deletes the address' queues (and their messages)."""
        return self._broker_exec("deleteAddress(java.lang.String,boolean)", [name, force])

    def create_queue(self, address: str, name: str, routing_type: str, durable: bool = True,
                     filter_string: str = "", max_consumers: int = -1,
                     purge_on_no_consumers: bool = False,
                     auto_create_address: bool = True) -> Any:
        return self._broker_exec(
            "createQueue(java.lang.String,java.lang.String,java.lang.String,java.lang.String,"
            "boolean,int,boolean,boolean)",
            [address, routing_type, name, filter_string or None, durable, max_consumers,
             purge_on_no_consumers, auto_create_address],
        )

    def destroy_queue(self, name: str, remove_consumers: bool,
                      auto_delete_address: bool = False) -> Any:
        return self._broker_exec("destroyQueue(java.lang.String,boolean,boolean)",
                                 [name, remove_consumers, auto_delete_address])

    def remove_message(self, q: QueueInfo, message_id: Any) -> bool:
        """Delete one message by ID (QueueControl.removeMessage). NOT read-only.

        Returns False when the message was not found (e.g. already consumed)."""
        value = self._post(
            {
                "type": "exec",
                "mbean": self.queue_mbean(q),
                "operation": "removeMessage(long)",
                "arguments": [int(message_id)],
            }
        )
        return bool(value)

    def browse(self, q: QueueInfo, page: int, page_size: int) -> list[MessageInfo]:
        """View messages without consuming them. page is 1-based."""
        value = self._post(
            {
                "type": "exec",
                "mbean": self.queue_mbean(q),
                "operation": "browse(int,int)",
                "arguments": [page, page_size],
            }
        )
        return [parse_message(m) for m in (value or []) if isinstance(m, dict)]
