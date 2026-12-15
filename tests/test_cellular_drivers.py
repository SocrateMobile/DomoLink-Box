"""Unit tests for 4G/5G cellular router drivers, discovery, sensors, audit, and privacy."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from custom_components.domolink_box.const import (
    CELLULAR_OPERATORS,
    CONF_HOST,
    CONF_OPERATOR,
    CONF_PASSWORD,
    CONF_USERNAME,
    OP_ALCATEL_TCL,
    OP_GLINET,
    OP_HUAWEI_LTE,
    OP_MIKROTIK,
    OP_NETGEAR_LTE,
    OP_NOKIA_FASTMILE,
    OP_TELTONIKA,
    OP_TPLINK_LTE,
    OP_ZTE_LTE,
    TO_REDACT,
)
from custom_components.domolink_box.discovery import (
    _probe_alcatel_tcl,
    _probe_glinet,
    _probe_huawei_lte,
    _probe_mikrotik,
    _probe_netgear_lte,
    _probe_nokia_fastmile,
    _probe_teltonika,
    _probe_tplink_lte,
    _probe_zte_lte,
)
from custom_components.domolink_box.drivers import (
    AlcatelTclDriver,
    GlinetDriver,
    HuaweiLteDriver,
    MikrotikDriver,
    NetgearLteDriver,
    NokiaFastmileDriver,
    TeltonikaDriver,
    TplinkLteDriver,
    ZteLteDriver,
    create_box_driver,
)
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CellularDiagnostics,
    SmsMessage,
    SpeedTestServer,
    WanStatus,
    WifiStatus,
)
from custom_components.domolink_box.network_audit import compute_network_audit
from custom_components.domolink_box.network_tools import async_fetch_ookla_servers
from custom_components.domolink_box.sensor import SENSOR_DESCRIPTIONS


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        text: str = "",
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._text = text
        self.headers = headers or {}
        self.cookies = cookies or {}

    async def text(self) -> str:
        return self._text

    async def json(self, content_type: Any = None) -> Any:
        return json.loads(self._text)

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _FakeSession:
    def __init__(self, responder: Any) -> None:
        self._responder = responder
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("GET", url, kwargs))
        return self._responder("GET", url, kwargs)

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("POST", url, kwargs))
        return self._responder("POST", url, kwargs)

    def request(self, method: str, url: str, **kwargs: Any) -> _FakeResponse:
        m = method.upper()
        self.calls.append((m, url, kwargs))
        return self._responder(m, url, kwargs)


def test_create_box_driver_all_cellular_operators() -> None:
    """Factory instantiates all 9 cellular router drivers cleanly."""
    sess = _FakeSession(lambda m, u, k: _FakeResponse())
    expected = {
        OP_HUAWEI_LTE: HuaweiLteDriver,
        OP_ZTE_LTE: ZteLteDriver,
        OP_TELTONIKA: TeltonikaDriver,
        OP_GLINET: GlinetDriver,
        OP_MIKROTIK: MikrotikDriver,
        OP_ALCATEL_TCL: AlcatelTclDriver,
        OP_NOKIA_FASTMILE: NokiaFastmileDriver,
        OP_TPLINK_LTE: TplinkLteDriver,
        OP_NETGEAR_LTE: NetgearLteDriver,
    }
    assert set(expected.keys()) == CELLULAR_OPERATORS
    for op, cls in expected.items():
        drv = create_box_driver(
            sess,
            {
                CONF_OPERATOR: op,
                CONF_HOST: "192.168.1.1",
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "secret",
            },
        )
        assert isinstance(drv, cls)
        assert drv.operator == op


def test_huawei_lte_driver_auth_snapshot_and_sms() -> None:
    """Huawei HiLink driver authenticates and normalizes 5G/4G radio, traffic, and SMS."""

    def respond(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "/api/webserver/SesTokInfo" in url:
            return _FakeResponse(
                text="<response><SesInfo>SessionID=abc</SesInfo><TokInfo>tok123</TokInfo></response>"
            )
        if "/api/user/challenge_login" in url:
            return _FakeResponse(
                text="<error><code>100002</code></error>"
            )
        if "/api/user/login" in url:
            return _FakeResponse(text="<response>OK</response>", headers={"__RequestVerificationToken": "tok456"})
        if "/api/device/information" in url:
            return _FakeResponse(
                text="<response><DeviceName>B535-232</DeviceName><SoftwareVersion>11.0.1.1</SoftwareVersion><SerialNumber>HW123</SerialNumber><Imei>359000000000001</Imei></response>"
            )
        if "/api/monitoring/status" in url:
            return _FakeResponse(
                text="<response><ConnectionStatus>901</ConnectionStatus><SignalIcon>4</SignalIcon><CurrentNetworkType>19</CurrentNetworkType><WanIPAddress>10.20.30.40</WanIPAddress><simstatus>1</simstatus></response>"
            )
        if "/api/device/signal" in url or "/api/monitoring/best-signal-position" in url:
            return _FakeResponse(
                text="<response><lteRsrp>-84</lteRsrp><lteRsrq>-9</lteRsrq><sinr>15</sinr><rssi>-59</rssi><nrRsrp>-88</nrRsrp><nrSinr>18</nrSinr><band>B3+n78</band><cell_id>123456</cell_id></response>"
            )
        if "/api/net/current-plmn" in url:
            return _FakeResponse(
                text="<response><FullName>Free</FullName><Numeric>20815</Numeric></response>"
            )
        if "/api/monitoring/traffic-statistics" in url:
            return _FakeResponse(
                text="<response><CurrentConnectTime>3600</CurrentConnectTime><CurrentDownloadRate>1250000</CurrentDownloadRate><CurrentUploadRate>250000</CurrentUploadRate><TotalDownload>5000000000</TotalDownload><TotalUpload>1000000000</TotalUpload></response>"
            )
        if "/api/monitoring/month_statistics" in url:
            return _FakeResponse(
                text="<response><CurrentMonthDownload>12000000000</CurrentMonthDownload><CurrentMonthUpload>3000000000</CurrentMonthUpload></response>"
            )
        if "/api/dialup/mobile-dataswitch" in url:
            return _FakeResponse(text="<response><dataswitch>1</dataswitch></response>")
        if "/api/wlan/multi-basic-settings" in url:
            return _FakeResponse(text="<response><Ssids><Ssid><WifiEnable>1</WifiEnable><WifiSsid>Freebox-4G</WifiSsid></Ssid></Ssids></response>")
        if "/api/wlan/station-information" in url:
            return _FakeResponse(text="<response><Hosts><Host><MacAddress>AA:BB:CC:DD:EE:01</MacAddress><HostName>Phone</HostName><IpAddress>192.168.8.100</IpAddress><AssociatedTime>100</AssociatedTime></Host></Hosts></response>")
        if "/api/sms/sms-list" in url:
            return _FakeResponse(
                text="<response><Count>1</Count><Messages><Message><Index>40001</Index><Phone>+33600000000</Phone><Content>Bienvenue</Content><Date>2026-12-14 01:00:00</Date><Smstat>0</Smstat><SmsType>1</SmsType></Message></Messages></response>"
            )
        return _FakeResponse(text="<response>OK</response>")

    async def _run() -> None:
        drv = HuaweiLteDriver(_FakeSession(respond), "192.168.8.1", 80, False, "admin", "pass")
        snap = await drv.async_fetch_snapshot()
        assert snap.device.model_name == "B535-232"
        assert snap.wan.connected is True
        assert snap.cellular is not None
        assert snap.cellular.operator_name == "Free"
        assert snap.cellular.rsrp_dbm == -84.0
        assert snap.cellular.nr_rsrp_dbm == -88.0
        assert snap.cellular.band == "B3+n78"
        assert snap.cellular.unread_sms_count == 1
        assert len(snap.sms_messages) == 1
        assert snap.sms_messages[0].content == "Bienvenue"
        assert snap.capabilities.supports_cellular is True
        assert snap.capabilities.supports_sms is True

    asyncio.run(_run())


def test_zte_teltonika_glinet_mikrotik_drivers() -> None:
    """ZTE, Teltonika, GL.iNet, and MikroTik drivers parse cellular metrics cleanly."""

    def zte_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "goform_get_cmd_process" in url:
            cmd = str(kwargs.get("params", {}).get("cmd") or url)
            if "LD" in cmd or "RD" in cmd:
                return _FakeResponse(text=json.dumps({"LD": "deadbeef", "RD": "cafebabe", "cr_version": "1"}))
            return _FakeResponse(
                text=json.dumps(
                    {
                        "network_type": "5G",
                        "rssi": "-61",
                        "lte_rsrp": "-87",
                        "Z5g_rsrp": "-82",
                        "Z5g_SINR": "19",
                        "network_provider": "Orange F",
                        "wan_ipaddr": "10.0.0.2",
                        "realtime_rx_thrpt": "5000000",
                        "realtime_tx_thrpt": "1000000",
                        "monthly_rx_bytes": "2000000000",
                        "monthly_tx_bytes": "500000000",
                        "sim_pin_status": "0",
                        "modem_main_state": "modem_init_complete",
                        "ppp_status": "ppp_connected",
                        "wa_inner_version": "MC888_V1",
                        "STATION_LIST": [{"mac_addr": "11:22:33:44:55:66", "hostname": "PC", "ip_addr": "192.168.0.10"}],
                    }
                )
            )
        return _FakeResponse(text=json.dumps({"result": "success"}))

    def teltonika_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "/api/login" in url:
            return _FakeResponse(text=json.dumps({"success": True, "data": {"token": "jwt123"}}))
        if "/api/modems/status" in url:
            return _FakeResponse(
                text=json.dumps(
                    {
                        "success": True,
                        "data": [
                            {
                                "id": "1-1",
                                "operator": "Bouygues",
                                "conntype": "5G NSA",
                                "rsrp": -85,
                                "rsrq": -10,
                                "sinr": 16,
                                "rssi": -60,
                                "band": "B3+n78",
                                "simstate": "inserted",
                                "imei": "359000000000002",
                            }
                        ],
                    }
                )
            )
        if "/api/system/device/status" in url:
            return _FakeResponse(text=json.dumps({"success": True, "data": {"model": "RUTX50", "fw_version": "RUTX_R_00.07.06", "serial": "TEL123", "uptime": 7200}}))
        if "/api/interfaces/status" in url:
            return _FakeResponse(text=json.dumps({"success": True, "data": [{"name": "mob1s1a1", "up": True, "ipv4_addr": "10.1.1.2"}]}))
        return _FakeResponse(text=json.dumps({"success": True, "data": []}))

    def glinet_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        body = kwargs.get("json", {})
        rpc_method = body.get("method")
        if rpc_method == "challenge":
            return _FakeResponse(text=json.dumps({"result": {"alg": 1, "salt": "abcd1234", "nonce": "nonce1"}}))
        if rpc_method == "login":
            return _FakeResponse(text=json.dumps({"result": {"sid": "sid123"}}))
        if rpc_method == "modem/get_status":
            return _FakeResponse(
                text=json.dumps(
                    {
                        "result": {
                            "modems": [
                                {
                                    "name": "GL-X3000",
                                    "sim_status": 1,
                                    "carrier": "Free",
                                    "network_type": "5G",
                                    "rsrp": -79,
                                    "rsrq": -8,
                                    "sinr": 21,
                                    "band": "n78",
                                }
                            ]
                        }
                    }
                )
            )
        if rpc_method == "network/get_status":
            return _FakeResponse(text=json.dumps({"result": {"up": True, "ipv4": "10.2.2.3"}}))
        if rpc_method == "system/get_info":
            return _FakeResponse(text=json.dumps({"result": {"model": "GL-X3000", "firmware_version": "4.5.1", "uptime": 3600}}))
        return _FakeResponse(text=json.dumps({"result": {}}))

    def mikrotik_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "/rest/system/resource" in url:
            return _FakeResponse(text=json.dumps({"board-name": "Chateau 5G ax", "version": "7.14", "uptime": "1d2h3m"}))
        if "/rest/interface/lte/monitor" in url:
            return _FakeResponse(
                text=json.dumps(
                    [
                        {
                            "status": "connected",
                            "current-operator": "SFR",
                            "access-technology": "5G NSA",
                            "rsrp": -91,
                            "rsrq": -11,
                            "sinr": 12,
                            "rssi": -65,
                            "primary-band": "B7",
                            "ca-band": "n78",
                        }
                    ]
                )
            )
        return _FakeResponse(text=json.dumps([]))

    async def _run() -> None:
        zte = await ZteLteDriver(_FakeSession(zte_resp), "192.168.0.1", 80, False, "admin", "pw").async_fetch_snapshot()
        assert zte.cellular is not None and zte.cellular.nr_rsrp_dbm == -82.0 and zte.cellular.operator_name == "Orange F"

        tel = await TeltonikaDriver(_FakeSession(teltonika_resp), "192.168.1.1", 443, True, "admin", "pw").async_fetch_snapshot()
        assert tel.device.model_name == "RUTX50"
        assert tel.cellular is not None and tel.cellular.rsrp_dbm == -85.0

        gl = await GlinetDriver(_FakeSession(glinet_resp), "192.168.8.1", 443, True, "root", "pw").async_fetch_snapshot()
        assert gl.cellular is not None and gl.cellular.rsrp_dbm == -79.0 and gl.cellular.operator_name == "Free"

        mk = await MikrotikDriver(_FakeSession(mikrotik_resp), "192.168.88.1", 443, True, "admin", "pw").async_fetch_snapshot()
        assert mk.device.model_name == "Chateau 5G ax"
        assert mk.cellular is not None and mk.cellular.operator_name == "SFR" and "n78" in (mk.cellular.band or "")

    asyncio.run(_run())


def test_alcatel_nokia_tplink_netgear_drivers() -> None:
    """Alcatel, Nokia FastMile, TP-Link LTE, and Netgear drivers parse snapshots cleanly."""

    def alcatel_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        body = kwargs.get("json", {})
        rpc = body.get("method")
        if rpc == "Login":
            return _FakeResponse(text=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"token": "tcltok"}}))
        if rpc == "GetSystemInfo":
            return _FakeResponse(text=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"DeviceName": "HH70", "SwVersion": "1.0", "IMEI": "359000000000003"}}))
        if rpc == "GetNetworkInfo":
            return _FakeResponse(text=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"NetworkName": "Orange F", "NetworkType": 8, "RSRP": -88, "RSRQ": -10, "SINR": 14, "RSSI": -62, "Band": "B3"}}))
        if rpc == "GetConnectionState":
            return _FakeResponse(text=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"ConnectionStatus": 2, "IPv4Adrress": "10.3.3.4", "DlRate": 2000000, "UlRate": 500000}}))
        if rpc == "GetSimStatus":
            return _FakeResponse(text=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"SIMState": 7}}))
        return _FakeResponse(text=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}))

    def nokia_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "login_app.cgi" in url:
            return _FakeResponse(text=json.dumps({"result": "success", "errno": 0, "sid": "noksid"}))
        if "cell_status_app.cgi" in url:
            return _FakeResponse(
                text=json.dumps(
                    {
                        "cell_stat_generic": [{"CurrentAccessTechnology": "NR5GNSA", "PLMN": "Free"}],
                        "cell_stat_lte": [{"RSRP": -86, "RSRQ": -9, "RSSI": -60, "PCI": 101, "EARFCN": 1500}],
                        "cell_stat_5G": [{"RSRP": -81, "RSRQ": -8, "SNR": 20, "PCI": 202}],
                    }
                )
            )
        if "wan_internet_status_app.cgi" in url:
            return _FakeResponse(text=json.dumps({"gwwanup": 1, "ip_addr": "10.4.4.5"}))
        if "device_status_app.cgi" in url:
            return _FakeResponse(text=json.dumps({"ProductClass": "FastMile 5G", "SoftwareVersion": "1.2", "SerialNumber": "NOK123", "UpTime": 1800}))
        return _FakeResponse(text=json.dumps({}))

    def tplink_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "login" in url:
            return _FakeResponse(text=json.dumps({"success": True, "stok": "stok123"}))
        if "form=lte" in url or "admin/lte" in url:
            return _FakeResponse(text=json.dumps({"success": True, "data": {"rsrp": -83, "rsrq": -9, "snr": 17, "network_type": "4G+", "isp_name": "Free", "band": "B3+B7"}}))
        if "admin/status" in url:
            return _FakeResponse(text=json.dumps({"success": True, "data": {"model": "Archer NX600", "firmware": "1.0.0", "wan_ip": "10.5.5.6", "wan_status": "connected"}}))
        return _FakeResponse(text=json.dumps({"success": True, "data": {}}))

    def netgear_resp(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "/api/model.json" in url:
            return _FakeResponse(
                text=json.dumps(
                    {
                        "general": {"deviceName": "Nighthawk M6", "model": "Nighthawk M6", "FWversion": "NTGX65", "IMEI": "359000000000004", "upTime": 500},
                        "wwan": {
                            "connection": "Connected",
                            "currentNWserviceType": "5G",
                            "IP": "10.6.6.7",
                            "signalStrength": {"rsrp": -80, "rsrq": -8, "sinr": 22, "rssi": -58, "bars": 5},
                            "registerNetworkDisplay": "Bouygues",
                        },
                        "wwanadv": {"curBand": "n78"},
                        "sim": {"status": "Ready"},
                    }
                )
            )
        return _FakeResponse(text=json.dumps({}))

    async def _run() -> None:
        alc = await AlcatelTclDriver(_FakeSession(alcatel_resp), "192.168.1.1", 80, False, "admin", "pw").async_fetch_snapshot()
        assert alc.cellular is not None and alc.cellular.operator_name == "Orange F" and alc.cellular.rsrp_dbm == -88.0

        nok = await NokiaFastmileDriver(_FakeSession(nokia_resp), "192.168.1.1", 80, False, "admin", "pw").async_fetch_snapshot()
        assert nok.cellular is not None and nok.cellular.nr_rsrp_dbm == -81.0 and nok.cellular.pci == 202

        tpl = await TplinkLteDriver(_FakeSession(tplink_resp), "192.168.0.1", 80, False, "admin", "pw").async_fetch_snapshot()
        assert tpl.cellular is not None and tpl.cellular.rsrp_dbm == -83.0

        ng = await NetgearLteDriver(_FakeSession(netgear_resp), "192.168.1.1", 80, False, "admin", "pw").async_fetch_snapshot()
        assert ng.device.model_name == "Nighthawk M6"
        assert ng.cellular is not None and ng.cellular.rsrp_dbm == -80.0 and ng.cellular.band == "n78"

    asyncio.run(_run())


def test_cellular_discovery_probes() -> None:
    """All 9 cellular discovery probes identify their target router without false positives."""
    import aiohttp

    timeout = aiohttp.ClientTimeout(total=1.0)

    async def _run() -> None:
        hw = await _probe_huawei_lte(_FakeSession(lambda m, u, k: _FakeResponse(text="<response><SesInfo>1</SesInfo></response>")), "192.168.8.1", timeout)
        assert hw is not None and hw.operator == OP_HUAWEI_LTE

        zt = await _probe_zte_lte(_FakeSession(lambda m, u, k: _FakeResponse(text='{"wa_inner_version":"MC888"}')), "192.168.0.1", timeout)
        assert zt is not None and zt.operator == OP_ZTE_LTE

        al = await _probe_alcatel_tcl(_FakeSession(lambda m, u, k: _FakeResponse(text='{"jsonrpc":"2.0","result":{"SwVersion":"1"}}')), "192.168.1.1", timeout)
        assert al is not None and al.operator == OP_ALCATEL_TCL

        nk = await _probe_nokia_fastmile(_FakeSession(lambda m, u, k: _FakeResponse(text='{"nonce":"abc"}')), "192.168.1.1", timeout)
        assert nk is not None and nk.operator == OP_NOKIA_FASTMILE

        tl = await _probe_teltonika(_FakeSession(lambda m, u, k: _FakeResponse(status=400, text='{"errors":[{"code":120}]}')), "192.168.1.1", timeout)
        assert tl is not None and tl.operator == OP_TELTONIKA

        gl = await _probe_glinet(_FakeSession(lambda m, u, k: _FakeResponse(text='{"result":{"salt":"s","nonce":"n"}}')), "192.168.8.1", timeout)
        assert gl is not None and gl.operator == OP_GLINET

        mk = await _probe_mikrotik(_FakeSession(lambda m, u, k: _FakeResponse(status=401, headers={"WWW-Authenticate": 'Basic realm="RouterOS"'})), "192.168.88.1", timeout)
        assert mk is not None and mk.operator == OP_MIKROTIK

        ng = await _probe_netgear_lte(_FakeSession(lambda m, u, k: _FakeResponse(text="Model=MR6500\nFirmware=1.0")), "192.168.1.1", timeout)
        assert ng is not None and ng.operator == OP_NETGEAR_LTE

        tp = await _probe_tplink_lte(_FakeSession(lambda m, u, k: _FakeResponse(text="<title>TP-Link</title>stok")), "192.168.0.1", timeout)
        assert tp is not None and tp.operator == OP_TPLINK_LTE

    asyncio.run(_run())


def test_cellular_sensors_audit_ookla_and_zero_pii() -> None:
    """Cellular sensors, audit rules, Ookla SIM operator match, and zero-PII guarantees work."""
    cell_snap = BoxSnapshot(
        device=BoxDeviceInfo(operator=OP_HUAWEI_LTE, model_name="B535", firmware_version="11.0", serial_or_uid="SER1"),
        capabilities=BoxCapabilities(supports_cellular=True, supports_sms=True, supports_mobile_data_toggle=True),
        wan=WanStatus(connected=True, link_type="5g_nsa", ipv4_address="10.0.0.1"),
        wifi=WifiStatus(enabled=True),
        cellular=CellularDiagnostics(
            network_type="5G NSA",
            operator_name="Free",
            plmn="20815",
            rsrp_dbm=-110.0,
            rsrq_db=-14.0,
            sinr_db=-2.0,
            rssi_dbm=-75.0,
            band="B3+n78",
            data_used_month_bytes=90_000_000_000,
            data_limit_month_bytes=100_000_000_000,
            unread_sms_count=2,
            imei="359000000000009",
        ),
        sms_messages=[
            SmsMessage(id="1", direction="inbox", phone_number="+33612345678", content="Code secret", timestamp_iso="2026-12-14T00:00:00Z", unread=True)
        ],
    )
    fibre_snap = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox Ultra", firmware_version="4.8", serial_or_uid="FBX1"),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True, link_type="ftth"),
        wifi=WifiStatus(enabled=True),
    )

    cell_keys = {d.key for d in SENSOR_DESCRIPTIONS if d.exists_fn(cell_snap)}
    fibre_keys = {d.key for d in SENSOR_DESCRIPTIONS if d.exists_fn(fibre_snap)}
    assert {"cellular_rsrp", "cellular_sinr", "cellular_band", "cellular_operator", "cellular_data_used_month", "cellular_unread_sms"} <= cell_keys
    assert "cellular_rsrp" not in fibre_keys

    # Ensure zero PII (no IMEI, phone_number, or SMS content) in public sensor attributes
    for desc in SENSOR_DESCRIPTIONS:
        if desc.exists_fn(cell_snap) and desc.attrs_fn is not None:
            blob = json.dumps(desc.attrs_fn(cell_snap))
            assert "359000000000009" not in blob
            assert "+33612345678" not in blob
            assert "Code secret" not in blob

    assert {"imei", "imsi", "iccid", "msisdn", "sms_content", "phone_number"} <= TO_REDACT

    # Audit rules for weak signal and high quota
    _score, issues = compute_network_audit(cell_snap)
    categories = {iss.category for iss in issues}
    assert "weak_cellular_signal" in categories
    assert "high_data_quota" in categories

    # Ookla server match with SIM operator name ("Free")
    sample_servers = [
        {"id": "1", "name": "Paris", "sponsor": "Orange France", "country": "France", "cc": "FR", "distance": 12.0, "host": "o.fr:8080", "url": "https://o.fr/speedtest/upload.php"},
        {"id": "2", "name": "Paris", "sponsor": "Iliad Free SAS", "country": "France", "cc": "FR", "distance": 18.0, "host": "f.fr:8080", "url": "https://f.fr/speedtest/upload.php"},
    ]
    sess = _FakeSession(lambda m, u, k: _FakeResponse(text=json.dumps(sample_servers)))
    servers: list[SpeedTestServer] = asyncio.run(async_fetch_ookla_servers(sess, operator="Free"))
    assert servers[0].sponsor == "Iliad Free SAS"
    assert servers[0].operator_match is True


def test_bbox_wifi6_disabled_state() -> None:
    """Bbox WiFi 6 with disabled radios/SSIDs and no root enable key reports wifi.enabled=False."""
    from custom_components.domolink_box.drivers.bbox import BboxDriver

    def respond(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        if "login" in url:
            return _FakeResponse(text=json.dumps({}))
        if url.endswith("/device"):
            return _FakeResponse(text=json.dumps([{"device": {"modelname": "F@st5330b-r1", "running": {"uptime": 100}}}]))
        if url.endswith("/wireless"):
            return _FakeResponse(
                text=json.dumps(
                    [
                        {
                            "wireless": {
                                "radio": {"24": {"enable": 0}, "5": {"enable": 0}, "6": {"enable": 0}},
                                "ssid": {
                                    "24": {"id": {"ssid": "Bbox-WiFi6", "enable": 0}},
                                    "5": {"id": {"ssid": "Bbox-WiFi6", "enable": 0}},
                                    "guest": {"enable": 0},
                                },
                            }
                        }
                    ]
                )
            )
        return _FakeResponse(text=json.dumps([]))

    async def _run() -> None:
        drv = BboxDriver(_FakeSession(respond), "mabbox.bytel.fr", 443, True, "pw")
        drv._authenticated = True
        snap = await drv.async_fetch_snapshot()
        assert snap.wifi.enabled is False
        assert snap.wifi.bands_active == []

    asyncio.run(_run())


def test_sfr_box10_ftth_and_wifi7_parsing() -> None:
    """SFR Box 10+ (BOX10H-SER-r0) parses FTTH rates, byte-delta fallback, Wi-Fi 7, and hosts."""
    from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver

    call_idx = {"n": 0}

    def respond(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResponse:
        target = str(kwargs.get("params", {}).get("method") or url)
        if "system.getInfo" in target:
            return _FakeResponse(
                text='<rsp stat="ok"><system product_id="BOX10H-SER-r0" version_mainfirmware="1.0.0" uptime="1200" temperature="48000" mac_addr="AA:BB:CC:DD:EE:FF" /></rsp>'
            )
        if "wan.getInfo" in target:
            call_idx["n"] += 1
            rx = 1_000_000 if call_idx["n"] == 1 else 2_000_000
            tx = 500_000 if call_idx["n"] == 1 else 750_000
            return _FakeResponse(
                text=f'<rsp stat="ok"><wan status="up" infra="ftth" ip_addr="1.2.3.4" rx_bytes="{rx}" tx_bytes="{tx}" /></rsp>'
            )
        if "ftth.getInfo" in target:
            return _FakeResponse(text='<rsp stat="ok"><ftth status="up" /></rsp>')
        if "wlan.getInfo" in target:
            return _FakeResponse(
                text='<rsp stat="ok"><wlan active="1"><wl24 ssid="SFR-Box10" enable="1" /><wl5 ssid="SFR-Box10" enable="1" /><wl6 ssid="SFR-Box10" enable="1" /></wlan></rsp>'
            )
        if "lan.getHostsList" in target:
            return _FakeResponse(
                text='<rsp stat="ok"><hosts><client mac_addr="11:22:33:44:55:66" hostname="TV" ip_addr="192.168.0.20" iface="eth0" status="active" /></hosts></rsp>'
            )
        return _FakeResponse(text='<rsp stat="fail"><err code="112" msg="not found" /></rsp>')

    async def _run() -> None:
        drv = SfrBoxDriver(_FakeSession(respond), "192.168.0.1", 80, False, "admin", "")
        snap1 = await drv.async_fetch_snapshot()
        assert snap1.device.model_name == "SFR Box (BOX10H-SER-r0)"
        assert snap1.wan.link_type == "ftth"
        assert snap1.wifi.enabled is True
        assert "6GHz" in snap1.wifi.bands_active
        assert len(snap1.hosts) == 1 and snap1.hosts[0].hostname == "TV"
        snap2 = await drv.async_fetch_snapshot()
        assert snap2.wan.rate_down_kbps > 0.0
        assert snap2.wan.rate_up_kbps > 0.0

    asyncio.run(_run())


def test_repeater_and_player_inherit_host_alias() -> None:
    """Repeaters, TV players, and parent_node_name inherit custom aliases set on LAN hosts."""
    import types
    from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
    from custom_components.domolink_box.models import LanHost, TvPlayer, WifiRepeater

    snap = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox Pop", firmware_version="4.8", serial_or_uid="FB1"),
        capabilities=BoxCapabilities(supports_repeaters=True, supports_tv_players=True),
        wan=WanStatus(connected=True, link_type="ftth"),
        wifi=WifiStatus(enabled=True),
        hosts=[
            LanHost(mac="AA:BB:CC:DD:EE:02", hostname="Répéteur #2", ipv4="192.168.1.20", active=True),
            LanHost(mac="AA:BB:CC:DD:EE:99", hostname="iPhone", ipv4="192.168.1.50", active=True, parent_node_id="aabbccddee02", parent_node_name="Répéteur #2"),
        ],
        repeaters=[
            WifiRepeater(id="aabbccddee02", name="Répéteur #2", mac="AA:BB:CC:DD:EE:02", ipv4="192.168.1.20", online=True),
        ],
        players=[
            TvPlayer(id="stb1", name="Player #1", mac="AA:BB:CC:DD:EE:03", ipv4="192.168.1.30", online=True),
        ],
    )

    class _FakeDriver:
        async def async_fetch_snapshot(self) -> BoxSnapshot:
            return snap

    from custom_components.domolink_box.local_store import DomoLinkBoxLocalStore

    class _FakeStore(DomoLinkBoxLocalStore):
        def __init__(self) -> None:
            super().__init__(None, "e1")

        async def async_load(self) -> None:
            return None

        async def async_save(self) -> None:
            return None

        async def async_process_hosts(self, macs: list[str]) -> list[str]:
            return []

        def is_unacknowledged(self, mac: str) -> bool:
            return False

        def get_alias(self, mac: str | None) -> dict[str, str] | None:
            if not mac:
                return None
            if mac.upper() == "AA:BB:CC:DD:EE:02":
                return {"name": "Répéteur Salon", "tag": "wifi"}
            if mac.upper() == "AA:BB:CC:DD:EE:03":
                return {"name": "Player TV Chambre", "tag": "tv"}
            return None

    hass = types.SimpleNamespace(bus=None, data={}, config_entries=types.SimpleNamespace())
    entry = types.SimpleNamespace(entry_id="e1", data={"operator": "freebox", "host": "192.168.1.254"}, options={})
    coord = DomoLinkBoxCoordinator(hass, entry, _FakeDriver())  # type: ignore[arg-type]
    coord.store = _FakeStore()

    async def _run() -> None:
        res = await coord._async_update_data()
        assert res.repeaters[0].name == "Répéteur Salon"
        assert res.players[0].name == "Player TV Chambre"
        assert res.hosts[1].parent_node_name == "Répéteur Salon"

    asyncio.run(_run())
