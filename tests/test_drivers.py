"""Раздел «Драйверы»: разбор ответов Windows, Windows Update, NVIDIA, задания, безопасность источников."""

import datetime as dt
import json
import os
import re
import threading
from pathlib import Path

import pytest

import driver_net
import drivers as dr

INV_JSON = json.dumps(
    {
        "Drivers": [
            {"Name": "NVIDIA GeForce GTX 650 Ti", "Class": "DISPLAY", "Mfr": "NVIDIA", "Provider": "NVIDIA",
             "Ver": "30.0.14.7212", "Date": "2022-09-20", "Signed": True, "Signer": "Microsoft", "Inf": "oem12.inf",
             "Id": "PCI\\VEN_10DE&DEV_11C6\\4&1", "Hw": ["PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043&REV_A1",
                                                     "PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043"]},
            {"Name": "Realtek PCIe GbE Family Controller", "Class": "NET", "Provider": "Realtek",
             "Ver": "10.50.511.2021",
             "Date": "2021-05-11", "Signed": True, "Inf": "oem3.inf", "Id": "PCI\\VEN_10EC&DEV_8168\\01",
             "Hw": "PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15"},
            {"Name": "Корневой USB-концентратор", "Class": "USB", "Provider": "Microsoft", "Ver": "10.0.1",
             "Date": "2006-06-21", "Signed": True, "Inf": "usbhub3.inf", "Id": "USB\\ROOT_HUB30\\4&1", "Hw": None},
            {"Name": "CH340", "Class": "PORTS", "Provider": "wch.cn", "Ver": "3.5", "Date": "2019-01-30",
             "Signed": False, "Inf": "oem31.inf", "Id": "USB\\VID_1A86&PID_7523\\5", "Hw": ["USB\\VID_1A86&PID_7523"]},
            {"Name": None, "Class": "SYSTEM", "Id": "X\\1"},
            {"Name": "Том", "Class": "VOLUME", "Id": "STORAGE\\VOLUME\\1"},
            {"Name": "дубль", "Class": "NET", "Id": "PCI\\VEN_10EC&DEV_8168\\01"},
        ],
        "Problems": [
            {"Name": "Bluetooth RFCOMM", "Class": "Bluetooth", "Id": "BTH\\1", "Code": 22, "Hw": [], "Status": "Error"},
            {"Name": None, "Class": None, "Id": "ACPI\\INT33A1\\0", "Code": 28, "Hw": ["ACPI\\INT33A1"],
             "Status": "Error"},
        ],
        "Protection": "on",
    },
    ensure_ascii=False,
)  # fmt: skip

TODAY = dt.date(2026, 12, 7)


def inv():
    return dr.parse_inventory("какой-то мусор\n" + INV_JSON)


def test_parse_inventory_hides_service_entries_and_sorts_by_importance():
    i = inv()
    assert [d.device for d in i.drivers][:2] == ["NVIDIA GeForce GTX 650 Ti", "Realtek PCIe GbE Family Controller"]
    assert len(i.drivers) == 4 and i.hidden == 3  # без имени, VOLUME, дубль
    assert i.protection == "on"
    gpu = i.drivers[0]
    assert gpu.vendor == "nvidia" and gpu.importance == 3 and gpu.class_ru == "Видеоадаптер"
    assert gpu.date == dt.date(2022, 9, 20) and gpu.signed is True
    net = i.drivers[1]
    assert net.hardware_ids == ["PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15"]  # строка → список


def test_problems_have_russian_descriptions_and_info_codes_last():
    i = inv()
    assert [p.code for p in i.problems] == [28, 22]
    p28, p22 = i.problems
    assert p28.name == "ACPI\\INT33A1\\0" and "не установлен" in p28.description and not p28.is_info
    assert "Windows Update" in p28.advice
    assert p22.is_info and "отключено" in p22.description
    assert "код 999" in dr.problem_text(999)
    for code in (10, 28, 31, 43, 45, 52):
        assert code in dr.CM_PROBLEMS


def test_inbox_drivers_are_never_old_and_filters():
    i = inv()
    usb = next(d for d in i.drivers if d.cls == "USB")
    assert usb.is_inbox and not usb.is_old(TODAY)
    assert {d.device for d in dr.filter_drivers(i.drivers, "", "old", TODAY)} == {
        "NVIDIA GeForce GTX 650 Ti", "Realtek PCIe GbE Family Controller", "CH340"
    }  # fmt: skip
    assert [d.device for d in dr.filter_drivers(i.drivers, "", "unsigned", TODAY)] == ["CH340"]
    assert [d.device for d in dr.filter_drivers(i.drivers, "realtek", "all", TODAY)] == [
        "Realtek PCIe GbE Family Controller"
    ]


def test_importance_badges():
    assert dr.importance_of("DISPLAY", "x") == 3
    assert dr.importance_of("MEDIA", "x") == 3
    assert dr.importance_of("NET", "x") == 3
    assert dr.importance_of("SYSTEM", "Intel(R) 100 Series Chipset SMBus") == 2
    assert dr.importance_of("SYSTEM", "Системный таймер") == 0
    assert dr.importance_of("MOUSE", "x") == 0
    assert dr.IMPORTANCE_RU[3] == "Важно"


def test_parse_date_formats():
    assert dr.parse_date("2024-07-09") == dt.date(2024, 7, 9)
    assert dr.parse_date("20240709000000.000000-000") == dt.date(2024, 7, 9)
    assert dr.parse_date("07/09/2024") == dt.date(2024, 7, 9)
    assert dr.parse_date("") is None and dr.parse_date("мусор") is None


WU_JSON = json.dumps(
    {
        "Result": 2,
        "Updates": [
            {"Id": "7aa0c3e2-2222-4b6c-8d9e-abcdef012345", "Title": "Realtek - Net - 10.68.815.2023",
             "Model": "Realtek PCIe GbE", "Class": "Net", "Hw": "PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15",
             "Date": "2023-08-15", "Size": 1900000, "Hidden": False},
            {"Id": "11111111-2222-3333-4444-555555555555", "Title": "Something - Display - 1.2.3.4",
             "Model": "GPU", "Class": "Display", "Hw": "PCI\\VEN_10DE&DEV_11C6", "Date": "2024-01-01", "Size": 5},
            {"Id": "не-guid; Remove-Item C:\\", "Title": "bad"},
            {"Id": "99999999-2222-3333-4444-555555555555", "Title": "hidden", "Hidden": True},
        ],
    }
)  # fmt: skip


def test_parse_wu_matches_devices_by_hardware_id():
    i = inv()
    ups = dr.parse_wu(WU_JSON, i.drivers)
    assert len(ups) == 2  # кривой GUID и скрытое обновление отброшены
    net = next(u for u in ups if u.driver_class == "NET")
    assert net.device == "Realtek PCIe GbE Family Controller" and net.cur_version == "10.50.511.2021"
    assert net.new_version == "10.68.815.2023" and net.new_date == dt.date(2023, 8, 15)
    assert net.update_id == "7aa0c3e2-2222-4b6c-8d9e-abcdef012345" and net.source_ru == "Windows Update"
    gpu = next(u for u in ups if u.driver_class == "DISPLAY")  # более общий ID (без SUBSYS) — тоже сопоставлен
    assert gpu.device == "NVIDIA GeForce GTX 650 Ti" and gpu.importance == 3


def test_wu_error_text():
    assert "нет подключения" in dr.wu_error_text("Exception from HRESULT: 0x8024402C")
    assert "служба Windows Update отключена" in dr.wu_error_text("... 0x80070422")
    assert dr.wu_error_text("").startswith("Windows Update не ответил")


# ------------------------------------------------------------------ NVIDIA
def test_nvidia_version_conversion():
    assert dr.nvidia_version("31.0.15.3623") == "536.23"
    assert dr.nvidia_version("30.0.14.7514") == "475.14"
    assert dr.nvidia_version("27.21.14.5671") == "456.71"
    assert dr.nvidia_version("1.2") == ""
    assert dr.nv_tuple("475.14") > dr.nv_tuple("472.12")


NV_XML = """<LookupValueSearch><LookupValues>
<LookupValue ParentID="85"><Name>GeForce GTX 650 Ti BOOST</Name><Value>683</Value></LookupValue>
<LookupValue ParentID="85"><Name>GeForce GTX 650 Ti</Name><Value>666</Value></LookupValue>
<LookupValue ParentID="84"><Name>GeForce GT 650M</Name><Value>636</Value></LookupValue>
</LookupValues></LookupValueSearch>"""


def nv_json(url="https://us.download.nvidia.com/Windows/475.14/475.14-desktop-win10-win11-64bit-international-dch-whql.exe",
            version="475.14", date="Tue Jul 09, 2024"):  # fmt: skip
    return json.dumps(
        {"Success": "1", "IDS": [{"downloadInfo": {
            "Success": "1", "ID": "228836", "Version": version, "Name": "GeForce%20Security%20Update%20Driver",
            "ReleaseDateTime": date.replace(" ", "%20"), "DownloadURL": url,
            "DetailsURL": "https://www.nvidia.com/Download/driverResults.aspx/228836/en-us",
            "DownloadURLFileSize": "740.75 MB", "IsWHQL": "1"}}]}
    )  # fmt: skip


def fake_get(responses, calls):
    def get(url):
        calls.append(url)
        assert driver_net.is_lookup_url(url), url
        for key, val in responses.items():
            if key in url:
                return val.encode()
        raise AssertionError(url)

    return get


def test_parse_nv_products_and_lookup():
    prods = dr.parse_nv_products(NV_XML)
    assert prods["geforce gtx 650 ti"] == (85, 666)
    assert dr.nv_model_name("NVIDIA GeForce GTX 650 Ti") == "GeForce GTX 650 Ti"
    nv = dr.parse_nv_lookup(nv_json())
    assert nv.version == "475.14" and nv.date == dt.date(2024, 7, 9) and nv.whql
    assert nv.name == "GeForce Security Update Driver"
    assert dr.size_from_text(nv.size_text) == int(740.75 * 1024**2)


def test_check_nvidia_finds_newer_legacy_driver_for_kepler():
    calls = []
    get = fake_get({"lookupValueSearch": NV_XML, "AjaxDriverService": nv_json()}, calls)
    ups, note, err = dr.check_nvidia(inv().drivers, get, win11=True)
    assert not err and len(ups) == 1
    u = ups[0]
    assert u.source == "nvidia" and u.new_version == "475.14" and u.cur_version.startswith("472.12")
    assert u.url.startswith("https://us.download.nvidia.com/") and u.publisher_re == dr.NV_PUBLISHER_RE
    assert "ветку поддержки 475.xx" in u.note  # честно: Kepler — только legacy-ветка
    assert "psid=85&pfid=666&osID=135" in calls[1]


def test_check_nvidia_up_to_date_and_bad_url_and_errors():
    i = inv()
    get = fake_get({"lookupValueSearch": NV_XML, "AjaxDriverService": nv_json(version="472.12")}, [])
    ups, note, err = dr.check_nvidia(i.drivers, get, win11=False)
    assert ups == [] and "новее у NVIDIA нет" in note
    evil = nv_json(url="https://evil.example.com/driver.exe")
    ups, note, err = dr.check_nvidia(
        i.drivers, fake_get({"lookupValueSearch": NV_XML, "AjaxDriverService": evil}, []), True
    )  # noqa: E501
    assert ups == [] and "не с домена nvidia.com" in note
    http = nv_json(url="http://us.download.nvidia.com/x.exe")
    ups, note, _ = dr.check_nvidia(
        i.drivers, fake_get({"lookupValueSearch": NV_XML, "AjaxDriverService": http}, []), True
    )  # noqa: E501
    assert ups == []

    def broken(url):
        raise driver_net.NetError("нет сети")

    ups, note, err = dr.check_nvidia(i.drivers, broken, True)
    assert ups == [] and "недоступен" in err
    no_gpu = [d for d in i.drivers if d.cls != "DISPLAY"]
    assert dr.check_nvidia(no_gpu, broken, True)[1] == "видеокарта NVIDIA не найдена"


def test_merge_updates_prefers_newer_source():
    i = inv()
    wu = dr.parse_wu(WU_JSON, i.drivers)
    get = fake_get({"lookupValueSearch": NV_XML, "AjaxDriverService": nv_json()}, [])
    nv, _n, _e = dr.check_nvidia(i.drivers, get, True)
    merged = dr.merge_updates(wu, nv)
    assert any(u.source == "nvidia" for u in merged)  # WU предлагает 1.2.3.4 (=12.34), NVIDIA новее
    wu_gpu = next(u for u in merged if u.source == "wu" and u.driver_class == "DISPLAY")
    assert "NVIDIA есть версия новее" in wu_gpu.note
    wu_gpu.new_version = "31.0.15.7514"  # 575.14 из WU новее 475.14 → карточку NVIDIA не показываем
    assert not any(u.source == "nvidia" for u in dr.merge_updates(wu, nv))


# ------------------------------------------------------------------ безопасность сети
def test_driver_net_allows_only_official_https_hosts():
    assert driver_net.is_lookup_url(dr.NV_PRODUCTS_URL)
    assert driver_net.is_lookup_url(dr.NV_LOOKUP_URL.format(psid=1, pfid=2, os=57, dch=1))
    assert not driver_net.is_lookup_url("http://www.nvidia.com/x")
    assert not driver_net.is_lookup_url("https://drivers.example.com/x")
    assert driver_net.is_download_url("https://us.download.nvidia.com/Windows/x.exe")
    assert driver_net.is_download_url("https://international.download.nvidia.com/x.exe")
    for bad in (
        "http://us.download.nvidia.com/x.exe",
        "https://nvidia.com.evil.ru/x.exe",
        "https://evilnvidia.com/x.exe",
        "https://us.download.nvidia.com:8443/x.exe",
        "ftp://us.download.nvidia.com/x.exe",
    ):
        assert not driver_net.is_download_url(bad), bad
    with pytest.raises(driver_net.NetError):
        driver_net.get("https://example.com/")
    with pytest.raises(driver_net.NetError):
        driver_net.download("https://example.com/x.exe", "/tmp/x.exe")


def test_redirect_guard_blocks_foreign_hosts():
    guard = driver_net._Guard(driver_net.is_download_url)
    with pytest.raises(driver_net.NetError):
        guard.redirect_request(None, None, 302, "Found", {}, "https://mirror.example.com/x.exe")


def test_official_links_for_browser():
    assert dr.is_official_url("https://www.intel.com/content/www/us/en/support/detect.html")
    assert dr.is_official_url(dr.catalog_url("PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15"))
    assert not dr.is_official_url("https://driverpack.example/x")
    assert not dr.is_official_url("http://www.intel.com/")
    url = dr.catalog_url("PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15")
    assert "SUBSYS" not in url and "VEN_10EC%26DEV_8168" in url


def test_vendor_tools_for_intel_and_amd_only_official_pages():
    d = dr.demo_backend().inv.drivers
    tools = dr.vendor_tools(d)
    assert [t.vendor for t in tools] == ["intel"]
    assert all(dr.is_official_url(t.url) for t in tools)
    amd = [dr.Driver("AMD Radeon RX 580", "DISPLAY", inf="oem9.inf", hardware_ids=["PCI\\VEN_1002&DEV_67DF"])]
    assert dr.vendor_tools(amd)[0].url.startswith("https://www.amd.com/")


def test_no_third_party_sources_in_code():
    src = Path(dr.__file__).read_text(encoding="utf-8") + Path(driver_net.__file__).read_text(encoding="utf-8")
    for bad in (
        "driverpack",
        "drivereasy",
        "snappy",
        "iobit",
        "Invoke-WebRequest",
        "Start-BitsTransfer",
        "DownloadFile",
    ):
        assert bad.lower() not in src.lower(), bad
    assert "Download()" in dr.JOB_PS  # WU скачивает сам Windows Update Agent


# ------------------------------------------------------------------ задания
def test_job_validation_rejects_injection(tmp_path):
    assert dr.Job(wu=["7aa0c3e2-2222-4b6c-8d9e-abcdef012345"]).validate() is None
    assert "идентификатор" in dr.Job(wu=["x'; Remove-Item C:\\ -r"]).validate()
    bad = dr.VendorItem("k", str(tmp_path / "a.exe"), "abc", dr.NV_PUBLISHER_RE)
    assert "контрольной суммы" in dr.Job(vendor=[bad]).validate()
    rel = dr.VendorItem("k", "a.exe", "A" * 64, dr.NV_PUBLISHER_RE)
    assert "полным" in dr.Job(vendor=[rel]).validate()
    assert "недопустимая" in dr.Job(export_to=str(tmp_path / "a';calc")).validate()
    assert "недопустимая" in dr.Job(add_from="relative\\path").validate()
    with pytest.raises(ValueError):
        dr.write_job(dr.Job(wu=["bad"]), str(tmp_path))


def test_write_job_and_read_status_incrementally(tmp_path):
    job = dr.Job(wu=["7aa0c3e2-2222-4b6c-8d9e-abcdef012345"], skip_restore=False)
    ps1, js, st = dr.write_job(job, str(tmp_path))
    assert Path(ps1).read_text(encoding="utf-8-sig").lstrip().startswith("param(")
    data = json.loads(Path(js).read_text(encoding="utf-8"))
    assert data["status"] == st and data["wu"] == job.wu and data["skip_restore"] is False
    exe, params = dr.job_command(ps1, js)
    assert exe.lower().endswith("powershell.exe") and "-WindowStyle Hidden" in params and f'-File "{ps1}"' in params
    with open(st, "a", encoding="utf-8") as fh:
        fh.write(
            '\ufeff{"stage":"restore","state":"ok"}\n{"key":"wu:1","stage":"done","ok":true,"code":2,"reboot":true}\n{"partial'
        )  # noqa: E501
    ev, off = dr.read_status(st, 0)
    assert [e.stage for e in ev] == ["restore", "done"] and ev[1].ok and ev[1].reboot and ev[1].code == 2
    with open(st, "a", encoding="utf-8") as fh:
        fh.write('":1}\n{"stage":"end"}\n')
    ev2, off2 = dr.read_status(st, off)
    assert [e.stage for e in ev2] == ["", "end"] and off2 > off


def test_job_script_creates_restore_point_before_anything_and_rechecks_vendor_files():
    ps = dr.JOB_PS
    assert ps.index("Checkpoint-Computer") < ps.index("CreateUpdateInstaller") < ps.index("Start-Process")
    assert "exit 3" in ps  # без точки восстановления установка не идёт (если не разрешили)
    assert ps.index("Get-AuthenticodeSignature") < ps.index("Start-Process")
    assert "Get-FileHash" in ps and "$v.sha256" in ps
    assert "Remove-" not in ps and "/delete-driver" not in ps  # ничего не удаляем автоматически
    assert "Type='Driver'" in dr.WU_SEARCH_PS and "IsInstalled=0" in dr.WU_SEARCH_PS
    assert "Download()" not in dr.WU_SEARCH_PS and "Install()" not in dr.WU_SEARCH_PS  # поиск — только поиск


def test_verify_file_requires_valid_signature_and_publisher(tmp_path):
    f = tmp_path / "d.exe"
    f.write_bytes(b"MZ")
    good = lambda a, t: (0, '{"Status":"Valid","Subject":"CN=NVIDIA Corporation, O=NVIDIA Corporation, C=US"}')  # noqa: E731
    other = lambda a, t: (0, '{"Status":"Valid","Subject":"CN=Evil Ltd, O=Evil"}')  # noqa: E731
    assert dr.verify_file(str(f), dr.NV_PUBLISHER_RE, lambda p: (True, ""), good)[0]
    ok, why = dr.verify_file(str(f), dr.NV_PUBLISHER_RE, lambda p: (True, ""), other)
    assert not ok and "издатель" in why
    ok, why = dr.verify_file(str(f), dr.NV_PUBLISHER_RE, lambda p: (False, "файл не подписан"), good)
    assert not ok and "не подписан" in why
    bad = lambda a, t: (0, '{"Status":"HashMismatch","Subject":"CN=NVIDIA Corporation, O=x"}')  # noqa: E731
    assert not dr.verify_file(str(f), dr.NV_PUBLISHER_RE, lambda p: (True, ""), bad)[0]
    assert dr.sha256_file(str(f)) == "9B8DB510EF42B8ED54A3712636FDA55A4F8CFCD5493E20B74AB00CD4F3979F2D"


def test_backups_index(tmp_path):
    d = str(tmp_path / "logs")
    assert dr.load_backups(d) == []
    dr.add_backup(d, "D:\\Копии\\Драйверы 1", 12, ts=1.0)
    dr.add_backup(d, "D:\\Копии\\Драйверы 2", 14, ts=2.0)
    dr.add_backup(d, "D:\\Копии\\Драйверы 1", 13, ts=3.0)
    b = dr.load_backups(d)
    assert [x["count"] for x in b] == [13, 14]
    folder = tmp_path / "exp" / "oem1.inf_amd64"
    folder.mkdir(parents=True)
    (folder / "oem1.inf").write_text("x")
    (folder / "a.sys").write_text("x")
    assert dr.count_infs(str(tmp_path / "exp")) == 1
    assert "Драйверы " in dr.export_folder_name("D:\\")


def test_fake_backend_job_flow(tmp_path):
    be = dr.demo_backend()
    job = dr.Job(wu=[be.wu[0].update_id])
    seen = []
    st, code, err = be.run_job(job, str(tmp_path), threading.Event(), seen.append)
    assert seen == [st] and code == 0 and err is None
    ev, _ = dr.read_status(st)
    assert [e.stage for e in ev][:2] == ["restore", "restore"] and ev[-1].stage == "end"


def test_system_backend_off_windows_reports_honestly(monkeypatch):
    monkeypatch.setattr(dr.sys, "platform", "linux")
    be = dr.SystemDriverBackend(runner=lambda a, t: (1, "x"), http_get=lambda u: b"", downloader=lambda *a: 0)
    assert "только в Windows" in be.inventory().error
    assert be.wu_search([])[1].startswith("Windows Update доступен только")
    assert not be.open_url("https://evil.example.com/")


def test_auto_mode_does_not_touch_drivers():
    import auto_clean

    src = Path(auto_clean.__file__).read_text(encoding="utf-8")
    assert "drivers" not in src and "driver_net" not in src


def test_history_knows_drivers_mode_but_not_as_disk_space():
    import history as hist

    assert hist.MODES["drivers"] == "Драйверы" and "drivers" not in hist.DISK_MODES


def test_downloads_dir_inside_app_data(tmp_path):
    assert (
        dr.downloads_dir(str(tmp_path)).startswith(str(tmp_path))
        and os.path.basename(dr.downloads_dir("x")) == "downloads"
    )  # noqa: E501


def test_real_pc_findings_intel_1968_date_virtual_adapters_and_apo_title():
    # Intel пишет в INF чипсета дату 18.07.1968 — это не «старый драйвер», а неизвестная дата
    assert dr.parse_date("1968-07-18") is None
    lpc = dr.Driver("Intel(R) LPC Controller (H610)", "SYSTEM", provider="INTEL", inf="oem18.inf",
                    date=dr.parse_date("1968-07-18"), hardware_ids=["PCI\\VEN_8086&DEV_7A87"])  # fmt: skip
    assert not lpc.is_old(TODAY) and lpc.importance == 2
    # виртуальные сетевые адаптеры не «важные»
    for hw in ("ms_ndiswanip", "Wintun", "root\\kdnic"):
        assert dr.Driver("WAN Miniport (IP)", "NET", hardware_ids=[hw]).importance == 0
    assert dr.Driver("Realtek PCIe GbE", "NET", hardware_ids=["PCI\\VEN_10EC&DEV_8168"]).importance == 3
    # версия в скобках в названии обновления WU
    js = json.dumps({"Updates": [{"Id": "11111111-2222-3333-4444-555555555555", "Hw": "SWC\\APO",
                                  "Title": "Microsoft Corporation AudioProcessingObject Driver Update (1.0.4.55794)",
                                  "Class": "AudioProcessingObject", "Model": "Voice Clarity"}]})  # fmt: skip
    u = dr.parse_wu(js, [])[0]
    assert u.new_version == "1.0.4.55794" and u.importance == 0
    assert dr.CLASS_RU["AUDIOPROCESSINGOBJECT"].startswith("Обработка звука")


def test_driver_net_ssl_is_lazy():
    src = Path(driver_net.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^(import ssl|from ssl )", src, re.M)
    assert driver_net.ssl_problem() == ""


def test_driver_net_and_backend_report_missing_ssl(monkeypatch):
    import builtins
    import sys

    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "ssl" or name.startswith("ssl."):
            raise ModuleNotFoundError("Standard library module 'ssl' was not found")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    monkeypatch.delitem(sys.modules, "ssl", raising=False)
    why = driver_net.ssl_problem()
    assert "SSL" in why and "NVIDIA" in why
    with pytest.raises(driver_net.NetError, match="SSL"):
        driver_net.get("https://www.nvidia.com/")
    ups, note, err = dr.SystemDriverBackend(http_get=lambda url: b"", downloader=lambda *a, **k: 0).nvidia([])
    assert ups == [] and note == "" and "SSL" in err
