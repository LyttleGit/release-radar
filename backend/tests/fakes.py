"""In-memory AWS (DynamoDB, SSM, Lambda) and HTTP test doubles for offline testing."""

from __future__ import annotations

import copy
import json
import re
import urllib.request
from collections.abc import Callable
from typing import Any

from release_radar.common.http import HttpResponse
from release_radar.db.serde import deserialize_item, from_attr, serialize_map


class FakeClientError(Exception):
    """Mimics `botocore.exceptions.ClientError` `.response` structure."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


_IF_NOT_EXISTS_RE = re.compile(
    r"^if_not_exists\(\s*([A-Za-z0-9_#]+)\s*,\s*(:[A-Za-z0-9_]+)\s*\)$"
)


class FakeDynamoDbClient:
    """High-fidelity single-table DynamoDB test double supporting PK/SK, GSI1, GSI2, and conditions."""

    def __init__(self) -> None:
        # table_name -> {(pk, sk): raw_ddb_item}
        self._tables: dict[str, dict[tuple[str, str], dict[str, dict[str, Any]]]] = {}

    def _table(self, name: str) -> dict[tuple[str, str], dict[str, dict[str, Any]]]:
        return self._tables.setdefault(name, {})

    def get_item(self, *, TableName: str, Key: dict[str, Any]) -> dict[str, Any]:
        pk = from_attr(Key["PK"])
        sk = from_attr(Key["SK"])
        item = self._table(TableName).get((pk, sk))
        return {"Item": copy.deepcopy(item)} if item else {}

    def put_item(self, *, TableName: str, Item: dict[str, Any]) -> dict[str, Any]:
        pk = from_attr(Item["PK"])
        sk = from_attr(Item["SK"])
        self._table(TableName)[(pk, sk)] = copy.deepcopy(Item)
        return {}

    def delete_item(self, *, TableName: str, Key: dict[str, Any]) -> dict[str, Any]:
        pk = from_attr(Key["PK"])
        sk = from_attr(Key["SK"])
        self._table(TableName).pop((pk, sk), None)
        return {}

    def batch_write_item(self, *, RequestItems: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        for table_name, requests in RequestItems.items():
            tbl = self._table(table_name)
            for req in requests:
                if "DeleteRequest" in req:
                    key = req["DeleteRequest"]["Key"]
                    tbl.pop((from_attr(key["PK"]), from_attr(key["SK"])), None)
                elif "PutRequest" in req:
                    item = req["PutRequest"]["Item"]
                    tbl[(from_attr(item["PK"]), from_attr(item["SK"]))] = copy.deepcopy(item)
        return {"UnprocessedItems": {}}

    def query(
        self,
        *,
        TableName: str,
        KeyConditionExpression: str,
        ExpressionAttributeValues: dict[str, Any],
        ExpressionAttributeNames: dict[str, str] | None = None,
        IndexName: str | None = None,
        FilterExpression: str | None = None,
        ExclusiveStartKey: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _ = ExclusiveStartKey
        names = ExpressionAttributeNames or {}
        vals = {k: from_attr(v) for k, v in ExpressionAttributeValues.items()}

        def _resolve_name(token: str) -> str:
            return names.get(token, token)

        all_py_items = [
            deserialize_item(raw) or {} for raw in self._table(TableName).values()
        ]

        if IndexName in ("GSI1", "GSI2"):
            pk_attr = f"{IndexName}PK"
            sk_attr = f"{IndexName}SK"
        else:
            pk_attr = "PK"
            sk_attr = "SK"

        # Parse KeyConditionExpression forms used by ReleaseRadarRepository:
        # 1. "#pk = :pk AND #sk >= :floor"
        # 2. "PK = :pk AND begins_with(SK, :sk_prefix)"
        matched: list[dict[str, Any]] = []
        for item in all_py_items:
            if pk_attr not in item or sk_attr not in item:
                continue
            if item[pk_attr] != vals[":pk"]:
                continue

            sk_val = str(item[sk_attr])
            if ">=" in KeyConditionExpression:
                if sk_val < str(vals[":floor"]):
                    continue
            elif "begins_with" in KeyConditionExpression:
                if not sk_val.startswith(str(vals[":sk_prefix"])):
                    continue

            if FilterExpression:
                # Supports `parent_ref = :pref`
                lhs, rhs = [p.strip() for p in FilterExpression.split("=", 1)]
                if item.get(_resolve_name(lhs)) != vals[rhs]:
                    continue

            matched.append(item)

        matched.sort(key=lambda it: str(it[sk_attr]))
        return {"Items": [serialize_map(it) for it in matched]}

    def update_item(
        self,
        *,
        TableName: str,
        Key: dict[str, Any],
        UpdateExpression: str,
        ExpressionAttributeValues: dict[str, Any],
        ExpressionAttributeNames: dict[str, str] | None = None,
        ConditionExpression: str | None = None,
        ReturnValues: str = "NONE",
    ) -> dict[str, Any]:
        names = ExpressionAttributeNames or {}
        vals = {k: from_attr(v) for k, v in ExpressionAttributeValues.items()}
        pk = from_attr(Key["PK"])
        sk = from_attr(Key["SK"])
        tbl = self._table(TableName)
        existing_raw = tbl.get((pk, sk))
        exists = existing_raw is not None
        current = deserialize_item(existing_raw) if existing_raw else {"PK": pk, "SK": sk}
        assert current is not None

        def _name(tok: str) -> str:
            return names.get(tok.strip(), tok.strip())

        if ConditionExpression:
            if ConditionExpression == "attribute_exists(PK)":
                if not exists:
                    raise FakeClientError("ConditionalCheckFailedException", "Item does not exist")
            elif "lock_expires_at < :now" in ConditionExpression:
                st_attr = _name("#st")
                cond_ok = (
                    (st_attr not in current)
                    or (current.get(st_attr) != vals[":running"])
                    or (int(current.get("lock_expires_at") or 0) < int(vals[":now"]))
                    or (
                        "active_run_id = :run_id" in ConditionExpression
                        and current.get("active_run_id") == vals.get(":run_id")
                    )
                )
                if not cond_ok:
                    raise FakeClientError("ConditionalCheckFailedException", "Sync lock held")

        expr = UpdateExpression.strip()
        if expr.upper().startswith("SET "):
            expr = expr[4:]

        # Split top-level comma assignments (respecting parentheses in `if_not_exists(a, :b)`).
        assignments: list[str] = []
        depth = 0
        buf: list[str] = []
        for ch in expr:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                assignments.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        if buf:
            assignments.append("".join(buf).strip())

        for assign in assignments:
            lhs_raw, rhs_raw = [p.strip() for p in assign.split("=", 1)]
            attr_name = _name(lhs_raw)
            m = _IF_NOT_EXISTS_RE.match(rhs_raw)
            if m:
                check_attr = _name(m.group(1))
                fallback_val = vals[m.group(2)]
                if not exists or check_attr not in current:
                    current[attr_name] = copy.deepcopy(fallback_val)
            else:
                current[attr_name] = copy.deepcopy(vals[rhs_raw])

        serialized = serialize_map(current)
        tbl[(pk, sk)] = serialized
        if ReturnValues == "ALL_NEW":
            return {"Attributes": copy.deepcopy(serialized)}
        return {}


class FakeSsmClient:
    """In-memory AWS SSM Parameter Store test double."""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.parameters: dict[str, str] = dict(initial or {})
        self.get_calls: int = 0
        self.put_calls: list[dict[str, Any]] = []

    def get_parameters(
        self,
        *,
        Names: list[str],
        WithDecryption: bool = True,
    ) -> dict[str, Any]:
        _ = WithDecryption
        self.get_calls += 1
        found = []
        invalid = []
        for name in Names:
            if name in self.parameters:
                found.append({"Name": name, "Value": self.parameters[name], "Type": "SecureString"})
            else:
                invalid.append(name)
        return {"Parameters": found, "InvalidParameters": invalid}

    def put_parameter(
        self,
        *,
        Name: str,
        Value: str,
        Type: str = "SecureString",
        Overwrite: bool = False,
    ) -> dict[str, Any]:
        if not Overwrite and Name in self.parameters:
            raise FakeClientError("ParameterAlreadyExists", Name)
        self.parameters[Name] = Value
        self.put_calls.append({"Name": Name, "Value": Value, "Type": Type})
        return {"Version": 1}


class FakeLambdaClient:
    """Records asynchronous Lambda invocations (`POST /v1/sync`)."""

    def __init__(self, *, should_fail: bool = False) -> None:
        self.invocations: list[dict[str, Any]] = []
        self.should_fail = should_fail

    def invoke(
        self,
        *,
        FunctionName: str,
        InvocationType: str,
        Payload: bytes,
    ) -> dict[str, Any]:
        if self.should_fail:
            raise RuntimeError("Simulated Lambda invoke failure")
        self.invocations.append(
            {
                "FunctionName": FunctionName,
                "InvocationType": InvocationType,
                "Payload": json.loads(Payload.decode("utf-8")),
            }
        )
        return {"StatusCode": 202}


RouteHandler = Callable[[urllib.request.Request], HttpResponse]


class FakeHttpTransport:
    """Programmable offline transport for `HttpClient`."""

    def __init__(self) -> None:
        self.requests: list[urllib.request.Request] = []
        self._handlers: list[tuple[Callable[[urllib.request.Request], bool], RouteHandler]] = []

    def add_json_route(
        self,
        url_substring: str,
        payload: Any,
        *,
        method: str | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")

        def _pred(req: urllib.request.Request) -> bool:
            if method and req.get_method().upper() != method.upper():
                return False
            return url_substring in req.full_url

        def _handle(req: urllib.request.Request) -> HttpResponse:
            return HttpResponse(
                status_code=status_code,
                headers=dict(headers or {"Content-Type": "application/json"}),
                body=body,
                url=req.full_url,
            )

        self._handlers.append((_pred, _handle))

    def add_custom_route(
        self,
        predicate: Callable[[urllib.request.Request], bool],
        handler: RouteHandler,
    ) -> None:
        self._handlers.append((predicate, handler))

    def __call__(self, req: urllib.request.Request, timeout: float) -> HttpResponse:
        _ = timeout
        self.requests.append(req)
        for pred, handler in self._handlers:
            if pred(req):
                return handler(req)
        return HttpResponse(
            status_code=404,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"error": f"Unmocked URL: {req.get_method()} {req.full_url}"}).encode(),
            url=req.full_url,
        )
