"""Tests for the native Kelio RPC client (kelio_rpc.py) — offline.

Every server response is faked (fixtures in tests/fixtures/rpc/ or built on
the fly). No network, no browser.
"""

import re
from datetime import date
from pathlib import Path

import pytest

from custom_components.kelio.kelio_rpc import (
    KelioAuthError,
    KelioRpcClient,
    KelioRpcError,
    _ts_pair,
    bwp_decode,
    bwp_encode,
    monday_of,
    parse_cells,
    parse_employee_ids,
    parse_grid_ids,
    parse_planning_resource,
    parse_rpc_uuid,
    parse_session_id,
)

FIXTURES = Path(__file__).parent / "fixtures" / "rpc"
MONDAY = date(2026, 12, 7)


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_monday_of():
    assert monday_of(date(2026, 12, 7)) == date(2026, 12, 7)
    assert monday_of(date(2026, 12, 9)) == date(2026, 12, 7)
    assert monday_of(date(2026, 12, 13)) == date(2026, 12, 7)


def test_ts_pair_uses_signed_gwt_long_words():
    assert _ts_pair(0x0000000180000000) == (1, -2147483648)
    assert _ts_pair(0x00000001FFFFFFFF) == (1, -1)
    assert _ts_pair(0x0000000100000000) == (1, 0)


def test_bwp_roundtrip():
    payload = '5,"com.bodet.bwt.core.type.communication.BWPRequest","x"'
    for key in ([3, 1, 4, 1, 5], [7], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]):
        encoded = bwp_encode(payload, key)
        assert encoded != payload
        assert bwp_decode(encoded) == payload


def test_bwp_decode_passes_through_clear_text():
    assert bwp_decode("10,\"x\",0,1") == "10,\"x\",0,1"


def test_parse_grid_ids():
    ids = parse_grid_ids(_fixture("getdatas-response.txt"))
    assert ids == [1712, 1860, 3694, 3743, 3922, 4103, 4122, 4132]


def test_parse_planning_resource_tracked_employee():
    agenda = parse_planning_resource(_fixture("getdatas-response.txt"), MONDAY, 3694)
    assert [day["date"] for day in agenda] == [
        "07/12/2026", "08/12/2026", "09/12/2026", "10/12/2026",
        "11/12/2026", "12/12/2026", "13/12/2026",
    ]
    assert agenda[0]["timeSlots"] == [
        {"start": "11:00", "end": "13:00"}, {"start": "14:00", "end": "19:00"},
    ]
    assert agenda[2]["timeSlots"] == []  # Wednesday 09/12: rest
    assert agenda[2]["mentions"] == ["RPLV"]
    assert agenda[2]["icons"] == []
    assert agenda[2]["patterns"] == ["IA=="]


def test_parse_planning_resource_extracts_mentions_icons_and_patterns():
    agenda = parse_planning_resource(_fixture("getdatas-response.txt"), MONDAY, 1860)
    assert agenda[1]["mentions"] == ["RPLV"]
    assert agenda[2]["mentions"] == ["ANIMA-OUV"]
    assert agenda[2]["icons"] == ["user_b.png"]
    assert agenda[2]["patterns"] == ["AA==", "ICAs"]


def test_parse_cells_keeps_arbitrary_day_codes():
    # RC and ATT are not hard-coded: any non-technical Kelio label is kept.
    payload = _fixture("getdatas-response.txt").replace('"RPLV"', '"RC"')
    payload = payload.replace('"RPS"', '"ATT"')
    rows = parse_cells(payload, MONDAY)
    assert rows[2][2]["mentions"] == ["RC"]
    assert rows[0][5]["mentions"] == ["ATT"]


def test_parse_planning_resource_unknown_employee():
    with pytest.raises(KelioRpcError, match="missing from grid"):
        parse_planning_resource(_fixture("getdatas-response.txt"), MONDAY, 99999)


def test_parse_employee_ids():
    assert parse_employee_ids(_fixture("getids-response.txt")) == \
        [1712, 1860, 3694, 3743, 3922, 4103, 4122, 4132]


def test_parse_session_id():
    m = re.search(r"600000,\d+,(\d{2,6})", _fixture("connect-planif-response.txt"))
    assert m, "fixture without SID"
    assert parse_session_id(_fixture("connect-planif-response.txt")) == int(m.group(1))


def test_parse_session_id_missing():
    with pytest.raises(KelioRpcError, match="planning session"):
        parse_session_id('3,"com.bodet.bwt.core.type.communication.BWPResponse"')


def test_parse_rpc_uuid():
    html = '<html><body>cfg.rpcToken="011bd8a3-2ee3-47b5-aa76-7d7b1216e626";</body></html>'
    assert parse_rpc_uuid(html) == "011bd8a3-2ee3-47b5-aa76-7d7b1216e626"


def test_parse_rpc_uuid_missing():
    with pytest.raises(KelioRpcError, match="[Uu]UID"):
        parse_rpc_uuid("<html></html>")


# --- full client against a faked session ---

OK = '1,"com.bodet.bwt.core.type.communication.BWPResponse"'

# resource id → name mapping (anonymized test data)
NAMES = {1712: "DUPONT", 1860: "MARTIN", 3694: "BERNARD", 3743: "PETIT",
         3922: "DURANT", 4103: "MOREAU", 4122: "SIMON", 4132: "MICHEL"}


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, url: str = "") -> None:
        self._body = body
        self.status = status
        self.url = url

    async def text(self) -> str:
        return self._body.decode("utf-8")

    async def read(self) -> bytes:
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info) -> None:
        return None


class FakeSession:
    """Faked aiohttp session: routes dispatches by payload method."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.dispatch_status = 200
        self.rpc_uuid = "011bd8a3-2ee3-47b5-aa76-7d7b1216e626"
        self.sid = 4571

    def _route(self, payload: str) -> str:
        m = re.search(r'"([A-Za-z]\w*)","com\.bodet\.[\w.]+Service"', payload)
        method = m.group(1) if m else "?"
        self.calls.append(method)
        if method == "connect":
            return _fixture("connect-planif-response.txt")
        if method == "getIdSalaries":
            return _fixture("getids-response.txt")
        if method == "getDatas":
            return _fixture("getdatas-response.txt")
        if method == "getValueForListeSalaries":
            m_id = re.search(r",3,1,(\d+),2,", payload)
            name = NAMES.get(int(m_id.group(1)), "?") if m_id else "?"
            return f'9,"...BWPResponse","NULL","...ValeurPersoBWT","{name}"'
        return OK

    def get(self, url: str, **kwargs) -> FakeResponse:
        self.calls.append(f"GET {url}")
        return FakeResponse(b'<html><input name="_csrf_bodet" value="csrf-1"></html>')

    def post(self, url: str, data=None, headers=None, **kwargs) -> FakeResponse:
        if "j_spring_security_check" in url:
            self.calls.append("POST login")
            return FakeResponse(
                f'<html>{self.rpc_uuid}</html>'.encode(),
                url="https://kelio.test/open/bwt/portail.jsp",
            )
        payload = data.decode("utf-8")
        payload = bwp_decode(payload)
        self.calls.append("POST dispatch")
        if self.dispatch_status != 200:
            return FakeResponse(b"<html>401</html>", status=self.dispatch_status)
        body = self._route(payload)
        return FakeResponse(body.encode("utf-8"))


@pytest.fixture
def fake_session(monkeypatch):
    sess = FakeSession()
    client = KelioRpcClient("https://kelio.test/open/login", "user", "pass")

    async def _no_session() -> None:
        client._session = sess

    monkeypatch.setattr(client, "_ensure_session", _no_session)
    client._session = sess
    client._owns_session = False
    return client, sess


async def test_fetch_agendas_end_to_end(fake_session):
    client, sess = fake_session
    agendas = await client.fetch_agendas([MONDAY, date(2026, 12, 14)], "BERNARD")
    assert set(agendas) == {MONDAY, date(2026, 12, 14)}
    agenda = agendas[MONDAY]
    assert agenda[0]["date"] == "07/12/2026"
    assert agenda[0]["timeSlots"][0] == {"start": "11:00", "end": "13:00"}
    assert agenda[6]["timeSlots"] == [{"start": "11:00", "end": "12:00"},
                                      {"start": "13:00", "end": "19:00"}]
    # the 2nd week is served by the same fixture: same shape
    assert len(agendas[date(2026, 12, 14)]) == 7
    assert "getIdSalaries" in sess.calls


async def test_fetch_agendas_unknown_name(fake_session):
    client, _ = fake_session
    with pytest.raises(KelioRpcError, match="not found"):
        await client.fetch_agendas([MONDAY], "NOBODY")


async def test_fetch_agendas_http_401(fake_session):
    client, sess = fake_session
    sess.dispatch_status = 401
    with pytest.raises(KelioRpcError, match="HTTP 401|login refused|CSRF"):
        await client.fetch_agendas([MONDAY], "BERNARD")


async def test_login_refused_raises_auth_error(fake_session, monkeypatch):
    client, sess = fake_session
    original_post = sess.post

    def refuse_login(url, data=None, headers=None, **kwargs):
        if "j_spring_security_check" in url:
            return FakeResponse(
                b"<html>login</html>",
                url="https://kelio.test/open/login?authenticationFailure",
            )
        return original_post(url, data=data, headers=headers, **kwargs)

    monkeypatch.setattr(sess, "post", refuse_login)

    with pytest.raises(KelioAuthError, match="login refused"):
        await client.login()
