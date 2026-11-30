from papoibot.games import Proc, SteamApp, _start_ticks, detect, scan_processes, steam_apps

APPS = {"3527290": SteamApp("3527290", "PEAK", "PEAK"),
        "312750": SteamApp("312750", "Final Fantasy IV (3D Remake)", "Final Fantasy IV")}
LIB = "/storage/SteamLibrary/steamapps/common"


def p(pid, *cmd, exe="", start=100):
    return Proc(pid, exe, tuple(cmd), start)


def run(procs, juegos=None, renombrar=None, ignorar=(), apps=APPS):
    return detect(procs, apps, juegos or {}, renombrar or {}, list(ignorar))


def test_nothing_open():
    assert run([p(1, "/usr/bin/zsh"), p(2, "/home/u/.local/share/Steam/ubuntu12_32/steam")]) is None


def test_proton_game_by_windows_path():
    d = run([p(5, "Z:\\storage\\SteamLibrary\\steamapps\\common\\PEAK\\PEAK.exe")])
    assert (d.key, d.query) == ("steam:3527290", "PEAK")


def test_native_steam_game_by_exe():
    assert run([p(5, "./game", exe=f"{LIB}/Final Fantasy IV/game.x86_64")]).key == "steam:312750"


def test_reaper_appid():
    d = run([p(5, "/home/u/.local/share/Steam/ubuntu12_32/reaper", "SteamLaunch", "AppId=3527290", "--", "x")])
    assert d.key == "steam:3527290"


def test_tools_and_unknown_appids_are_not_games():
    procs = [p(5, f"/home/u/.local/share/Steam/steamapps/common/Proton 10.0/proton", "waitforexitandrun"),
             p(6, "/x/reaper", "SteamLaunch", "AppId=999")]
    assert run(procs) is None


def test_trademarks_are_stripped():
    apps = {"9": SteamApp("9", "DOOM® Eternal™", "DOOMEternal")}
    assert run([p(5, f"{LIB}/DOOMEternal/DOOMEternalx64vk.exe")], apps=apps).query == "DOOM Eternal"


def test_rename_steam_name():
    d = run([p(5, f"{LIB}/Final Fantasy IV/FF4.exe")], renombrar={"final fantasy iv (3d remake)": "Final Fantasy IV"})
    assert d.query == "Final Fantasy IV"


def test_native_table_matches_cmdline_not_comm():
    d = run([p(7, "/usr/bin/java", "-cp", "/home/u/.minecraft/libraries/x.jar", "net.minecraft.client.main.Main")],
            juegos={"minecraft": "Minecraft"})
    assert (d.key, d.query) == ("juego:minecraft", "Minecraft")


def test_latest_started_game_wins_using_its_oldest_process():
    procs = [p(5, f"{LIB}/PEAK/PEAK.exe", start=100), p(6, f"{LIB}/PEAK/crashpad.exe", start=900),
             p(7, f"{LIB}/Final Fantasy IV/FF4.exe", start=500)]
    assert run(procs).key == "steam:312750"  # PEAK empezó en 100 aunque tenga un hijo de 900


def test_ignore_by_appid_and_text():
    procs = [p(5, f"{LIB}/PEAK/PEAK.exe"), p(7, "/usr/bin/java", "minecraft", "--demo")]
    assert run(procs, juegos={"minecraft": "Minecraft"}, ignorar=["3527290", "--demo"]) is None


def test_start_ticks_with_spaces_in_comm():
    stat = "1234 (Web Content) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 4242 19 20"
    assert _start_ticks(stat) == 4242


def test_scan_processes_reads_proc(tmp_path):
    d = tmp_path / "42"
    d.mkdir()
    (d / "cmdline").write_bytes(b"/usr/bin/java\0-jar\0mc.jar\0")
    (d / "stat").write_text("42 (java) S" + " 0" * 18 + " 777 0")
    (tmp_path / "43").mkdir()  # desapareció a mitad de la lectura
    (tmp_path / "self").mkdir()
    [proc] = scan_processes(tmp_path)
    assert (proc.pid, proc.cmdline, proc.start) == (42, ("/usr/bin/java", "-jar", "mc.jar"), 777)


def test_steam_apps_reads_every_library_and_skips_tools(tmp_path):
    root, other = tmp_path / "Steam", tmp_path / "lib2"
    (root / "steamapps").mkdir(parents=True)
    (other / "steamapps").mkdir(parents=True)
    (root / "steamapps/libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n "0" {{ "path" "{root}" }}\n "1" {{ "path" "{other}" }}\n}}')
    (root / "steamapps/appmanifest_1.acf").write_text('"AppState"{ "appid" "1" "name" "Proton 10.0" "installdir" "Proton 10.0" }')
    (other / "steamapps/appmanifest_2.acf").write_text('"AppState"\n{\n\t"appid"\t\t"2"\n\t"name"\t\t"PEAK"\n\t"installdir"\t\t"PEAK"\n}')
    assert steam_apps(root) == {"2": SteamApp("2", "PEAK", "PEAK")}
