#!/usr/bin/env python3
"""Synthetic integration test: real subprocess/locking and mocked Wine executables.
No Steam data, Wine installation, or network access required.
"""
import os
import hashlib
import json
from pathlib import Path
import shutil
import shlex
import signal
import subprocess
import sys
import tempfile
import time

FAKE = r'''import os, pathlib, subprocess, sys, time
name = sys.argv[1]
args = sys.argv[2:]
prefix = pathlib.Path(os.environ["WINEPREFIX"])
with open(os.environ["MOCK_EVENTS"],"a") as f:
    if name == "wineserver":
        f.write("server " + " ".join(args) + "\n")
        f.flush()
        blocked=prefix/"mock-d9vk-active"
        if args==["-k"]: blocked.unlink(missing_ok=True)
        if args==["-w"] and blocked.exists():
            # Simulate the remaining game/driver process until prefix stop.
            time.sleep(120)
        sys.exit(0)
    if args[0] == "wineboot":
        f.write("boot\n")
        assert "SteamGameId" not in os.environ
        (prefix / "drive_c/windows/syswow64").mkdir(parents=True,exist_ok=True)
        # Registry files appear AFTER wineboot exits, as with real wineserver.
        subprocess.Popen([sys.executable, "-c",
            "import pathlib,sys,time; time.sleep(0.8); p=pathlib.Path(sys.argv[1]); (p/'system.reg').touch(); (p/'user.reg').touch()", str(prefix)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        sys.exit(0)
    if args[0] == "winepath":
        if "d9vk-test" in args[-1]:
            print("Z:"+args[-1].replace("/","\\"))
        else: print("converted-path")
        sys.exit(0)
    shim = args[0].lower().endswith("steam.exe")
    if shim: args = args[1:]
    evaluator = args[0].lower().endswith("iscriptevaluator.exe")
    if evaluator:
        assert pathlib.Path.cwd().samefile(os.environ["STEAM_COMPAT_CLIENT_INSTALL_PATH"])
        if "--get-current-step" in args:
            assert not shim
            f.write("poll\n")
            print("progress-output")
            sys.exit(0)
        assert shim
        f.write("installer-start\n")
    else:
        assert shim
        f.write("game-start\n")
        if "--expect-dxmt" in args:
            assert os.environ["CX_ACTIVE_GRAPHICS_BACKEND"] == "dxmt"
            assert pathlib.Path(os.environ["WINEDLLPATH_PREPEND"]).is_dir()
            assert not any(a.startswith("STEAMPLAY_INTEL_GRAPHICS=") for a in args)
        elif "--expect-radv" in args:
            assert os.environ["CX_LIBVULKAN"].endswith("mock-vulkan-loader.dylib")
            assert os.environ["VK_DRIVER_FILES"].endswith("radeon_icd.json")
            assert os.environ["METALVULKAN"]=="0"
            assert set(("no_descriptor_heap","no_upload_hvv","single_queue","log_memory_budget")) <= set(os.environ["VKD3D_CONFIG"].split(","))
            assert "dxgi,d3d12,d3d12core=n" in os.environ["WINEDLLOVERRIDES"]
            assert (prefix/"drive_c/windows/system32/d3d12.dll").read_bytes()==b"native-radv"
            assert (prefix/"drive_c/windows/syswow64/d3d9.dll").read_bytes()==b"wine-original"
            assert not (prefix/"drive_c/windows/system32/metalvulkan.dll").exists()
        elif "--expect-d9vk" in args:
            assert os.environ["CX_LIBVULKAN"].endswith("metalvulkan.so")
            assert "d3d9=n" in os.environ["WINEDLLOVERRIDES"]
            assert (prefix/"drive_c/windows/syswow64/d3d9.dll").read_bytes()==b"legacy-d3d9"
            assert (prefix/"drive_c/windows/system32/dxgi.dll").read_bytes()==b"wine-original"
            assert "d9vk-test" in os.environ["DXVK_STATE_CACHE_PATH"]
            assert os.environ["DXVK_STATE_CACHE_PATH"].startswith("Z:\\")
            assert os.environ["DXVK_STATE_CACHE"]=="1"
            assert os.environ["DXVK_ASYNC"]=="1"
            assert os.environ["DXVK_CONFIG_FILE"].endswith("\\steamplay-intel-d9vk.conf")
            if "--stuck-exit" in args: (prefix/"mock-d9vk-active").touch()
        elif "--expect-dxvk" in args or "--expect-vkd3d" in args:
            assert os.environ["CX_ACTIVE_GRAPHICS_BACKEND"]=="wined3d"
            assert os.environ["CX_LIBVULKAN"].endswith("metalvulkan.so")
            assert "d3d9,dxgi,d3d11,d3d10core=n" in os.environ["WINEDLLOVERRIDES"]
            assert (prefix/"drive_c/windows/syswow64/d3d9.dll").read_bytes()==b"native-d3d"
            if "--expect-vkd3d" in args:
                assert "d3d12,d3d12core=n" in os.environ["WINEDLLOVERRIDES"]
                assert (prefix/"drive_c/windows/system32/d3d12.dll").read_bytes()==b"native-d3d"
            assert not any(a.startswith("STEAMPLAY_INTEL_GRAPHICS=") for a in args)
        else:
            assert os.environ["CX_ACTIVE_GRAPHICS_BACKEND"] == "wined3d"
            assert "WINEDLLPATH_PREPEND" not in os.environ
if evaluator:
    if "--fail" in args: sys.exit(7)
    deadline=time.monotonic()+120
    while not pathlib.Path(os.environ["MOCK_RELEASE"]).exists():
        if time.monotonic()>deadline: sys.exit(90)
        time.sleep(.05)
    with open(os.environ["MOCK_EVENTS"],"a") as f: f.write("installer-end\n")
    print("installer-output")
else:
    if "--hold" in args: time.sleep(120)
    if "--game-fail" in args: sys.exit(19)
    print("game-output")
'''

def check(runner):
    with tempfile.TemporaryDirectory(prefix="intel-runner-test-") as temp:
        root=Path(temp); tool=root/"tool"; tool.mkdir()
        shutil.copyfile(runner,tool/"run")
        runtime=tool/"runtime"
        fake_script=root/"fake-wine.py"
        fake_script.write_text(FAKE)
        for name in ("wine","wineserver"):
            path=runtime/"bin"/name; path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text("#!/bin/sh\nexec " + shlex.quote(sys.executable) + " " +
                            shlex.quote(str(fake_script)) + " " + name + ' "$@"\n')
            path.chmod(0o755)
        for rel in ("bridge/steam.exe","bridge/steamclient.dll","bridge/steamclient64.dll","bridge/tier0_s64.dll","bridge/vstdlib_s64.dll","bridge/legacycompat/Steam.dll","runtime/lib/wine/i386-windows/lsteamclient.dll","runtime/lib/wine/x86_64-windows/lsteamclient.dll","runtime/lib/wine/x86_64-unix/lsteamclient.so"):
            path=tool/rel; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(b"mock")
        client=root/"Steam Client"; (client/"legacycompat").mkdir(parents=True)
        (client/"steamclient.dylib").touch(); evaluator=client/"legacycompat/iscriptevaluator.exe"; evaluator.touch()
        client_alias=root/"Client Alias"; client_alias.symlink_to(client.resolve(),target_is_directory=True)
        data=root/"compatdata/12345"; events=root/"events"; events.touch(); release=root/"release"
        tracking_log = root/"logs/console_log.txt"
        tracking_log.parent.mkdir()
        tracking_log.write_text('Game process added : AppID 12345 "", ProcID 99\n')
        env=dict(os.environ,STEAM_COMPAT_DATA_PATH=str(data),STEAM_COMPAT_CLIENT_INSTALL_PATH=str(client_alias),STEAM_COMPAT_APP_ID="12345",SteamAppId="12345",SteamGameId="12345",MOCK_EVENTS=str(events),MOCK_RELEASE=str(release))
        cmd=[sys.executable,str(tool/"run")]
        def call(*args): return subprocess.run(cmd+list(map(str,args)),env=env,capture_output=True,text=True,timeout=60)
        def until(text):
            deadline=time.monotonic()+60
            while text not in events.read_text():
                if setup.poll() is not None:
                    output, err = setup.communicate()
                    log = data / "steamplay-intel-run.log"
                    raise AssertionError(f"Installer exited {setup.returncode} before {text}: {output} {err}\n{log.read_text() if log.exists() else 'No runner log'}")
                assert time.monotonic()<deadline, events.read_text()
                time.sleep(.05)
        setup=subprocess.Popen(cmd+["run",str(evaluator),r"legacycompat\evaluatorscript_12345.vdf"],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        polls=[]
        try:
            until("installer-start")
            for _ in range(3):
                polls.append(subprocess.Popen(cmd+["run",str(evaluator),"--get-current-step","12345"],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True))
            for poll in polls:
                output,err=poll.communicate(timeout=60)
                assert poll.returncode==0 and output.strip()=="progress-output",(output,err)
                assert setup.poll() is None,(setup.poll(),events.read_text())
            assert "server -k" not in events.read_text()
            with tracking_log.open("a") as f:
                f.write('Game process added : AppID 12345 "", ProcID 20522, IP 0.0.0.0:0\n')
                f.write('Game process added : AppID 99999 "", ProcID 777\n')
            release.touch()
            until("installer-end")
            # Longer than the fixed minimum quiet interval: the actual
            # process removal event, not an arbitrary sleep, releases setup.
            time.sleep(3.6)
            assert setup.poll() is None, "Steam still tracks the evaluator but the runner exited"
            with tracking_log.open("a") as f:
                f.write('Game process removed: AppID 12345 "", ProcID 20522\n')
            output,err=setup.communicate(timeout=60)
            assert "INSTALL_TRACKING_CLEAR=1" in (data/"steamplay-intel-run.log").read_text()
            assert setup.returncode==0 and output.strip()=="installer-output",(output,err)
        finally:
            release.touch()
            for proc in polls+[setup]:
                if proc.poll() is None: proc.terminate(); proc.wait(timeout=20)
        failed=call("run",evaluator,"--fail")
        assert failed.returncode==7,failed
        game=call("waitforexitandrun",root/"Game Folder/game.exe")
        assert game.returncode==0 and game.stdout.strip()=="game-output",game
        path=call("getcompatpath",root/"Game Folder")
        assert path.returncode==0 and path.stdout.strip()=="converted-path",path
        assert call("getcompatpath").stdout.strip()==str(data)
        lines=events.read_text().splitlines()
        assert lines.count("boot")==1,lines
        runner_log=(data/"steamplay-intel-run.log").read_text()
        assert "PREFIX_WAITING_FOR_REGISTRY" in runner_log,runner_log
        assert "PREFIX_INITIALIZATION_READY" in runner_log,runner_log
        assert lines.count("poll")==3,lines
        assert "server -w" in lines and "server -k" not in lines,lines
        hold=subprocess.Popen(cmd+["run",str(root/"game.exe"),"--hold"],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            deadline=time.monotonic()+60
            while events.read_text().splitlines().count("game-start")<2:
                assert time.monotonic()<deadline
                time.sleep(.05)
            hold.send_signal(signal.SIGTERM)
            output,err=hold.communicate(timeout=60)
            assert hold.returncode==143,(hold.returncode,output,err)
        finally:
            if hold.poll() is None: hold.kill(); hold.wait()
        assert events.read_text().splitlines().count("server -k")==1
        assert call("run",root/"game.exe").returncode==0
        # Exercise the new game-only overlay without a real GPU or Wine.
        overlay=runtime/"lib/renderers/dxmt"
        for arch,folder in (("x86_64-windows","system32"),("i386-windows","syswow64")):
            for name in ("d3d11.dll","dxgi.dll","winemetal.dll"):
                p=overlay/arch/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b"mock")
            p=runtime/"lib/wine"/arch/"winemetal.dll"; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b"mock")
        p=overlay/"x86_64-unix/winemetal.so"; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b"mock")
        dx=call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=dxmt","--expect-dxmt")
        assert dx.returncode==0,dx
        assert (data/"pfx/drive_c/windows/system32/winemetal.dll").is_file()
        assert call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=wined3d").returncode==0
        # A matched native Vulkan stack is staged only inside this game's
        # prefix. Original builtins must be restored, even on game failure.
        metal=runtime/"lib/renderers/metalvulkan"
        for arch,folder in (("x86_64-windows","system32"),("i386-windows","syswow64")):
            for name in ("d3d9.dll","dxgi.dll","d3d11.dll","d3d10core.dll") + (("d3d12.dll","d3d12core.dll") if folder=="system32" else ()):
                p=metal/arch/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b"native-d3d")
                original=data/"pfx/drive_c/windows"/folder/name
                original.parent.mkdir(parents=True,exist_ok=True)
                original.write_bytes(b"wine-original")
            p=runtime/"lib/wine"/arch/"metalvulkan.dll"; p.write_bytes(b"mock-module")
        unix=runtime/"lib/wine/x86_64-unix"
        (unix/"metalvulkan").mkdir()
        for p in (unix/"metalvulkan.so",unix/"metalvulkan/libMoltenVK.dylib",unix/"metalvulkan/MoltenVK_icd.json"):
            p.write_bytes(b"mock")
        for backend in ("dxvk","vkd3d"):
            result=call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS="+backend,"--expect-"+backend)
            assert result.returncode==0,result
            assert (data/"pfx/drive_c/windows/syswow64/d3d9.dll").read_bytes()==b"wine-original"
            assert (data/"pfx/drive_c/windows/system32/d3d12.dll").read_bytes()==b"wine-original"
            assert not (data/"pfx/drive_c/windows/system32/metalvulkan.dll").exists()
            assert not (data/".steamplay-intel-renderer-active").exists()
        for arch in ("x86_64-windows","i386-windows"):
            p=runtime/"lib/renderers/d9vk-test"/arch/"d3d9.dll"
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(b"legacy-d3d9")
        legacy=call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=d9vk","--expect-d9vk")
        assert legacy.returncode==0,legacy
        assert (data/"pfx/drive_c/windows/syswow64/d3d9.dll").read_bytes()==b"wine-original"
        assert not (data/".steamplay-intel-renderer-active").exists()
        config=data/"graphics-cache/d9vk-test/steamplay-intel-d9vk.conf"
        assert "dxvk.numAsyncThreads = 4" in config.read_text()
        assert "D9VK_SHUTDOWN_GRACEFUL" in (data/"steamplay-intel-run.log").read_text()
        stuck=call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=d9vk","--expect-d9vk","--stuck-exit")
        assert stuck.returncode==0,stuck
        assert not (data/"pfx/mock-d9vk-active").exists()
        assert "D9VK_SHUTDOWN_COMPLETE" in (data/"steamplay-intel-run.log").read_text()
        assert not (data/".steamplay-intel-renderer-active").exists()
        print("INTEL_D9VK_TEST_RESTORE_OK")
        print("INTEL_D9VK_PREFIX_SHUTDOWN_OK")
        native=runtime/"lib/renderers/radv-test"
        (native/"x86_64-windows").mkdir(parents=True)
        for name in ("dxgi.dll","d3d12.dll","d3d12core.dll"):
            (native/"x86_64-windows"/name).write_bytes(b"native-radv")
        loader=root/"mock-vulkan-loader.dylib"
        icd=root/"radeon_icd.json"
        loader.touch(); icd.touch()
        (native/"source.json").write_text(json.dumps({"loader":str(loader),"icd":str(icd)}))
        radv=call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=radv-vkd3d","--expect-radv")
        assert radv.returncode==0,radv
        assert (data/"pfx/drive_c/windows/system32/d3d12.dll").read_bytes()==b"wine-original"
        assert not (data/".steamplay-intel-renderer-active").exists()
        print("INTEL_RADV_TEST_RESTORE_OK")
        failed=call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=vkd3d","--expect-vkd3d","--game-fail")
        assert failed.returncode==19,failed
        assert (data/"pfx/drive_c/windows/system32/d3d12.dll").read_bytes()==b"wine-original"
        assert not (data/".steamplay-intel-renderer-active").exists()
        # Simulate the on-disk state left by a SIGKILL after native DLL copy.
        journal=data/".steamplay-intel-renderer-active"
        rel="syswow64/d3d9.dll"
        target=data/"pfx/drive_c/windows"/rel
        backup=journal/rel
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"wine-original")
        (journal/"manifest.json").write_text(json.dumps([{
            "path":rel,"original":hashlib.sha256(b"wine-original").hexdigest(),
            "installed":hashlib.sha256(b"native-d3d").hexdigest(),"mode":0o644
        }]))
        target.write_bytes(b"native-d3d")
        assert call("run",root/"game.exe","STEAMPLAY_INTEL_GRAPHICS=wined3d").returncode==0
        assert target.read_bytes()==b"wine-original"
        assert not journal.exists()
        assert "GRAPHICS_RECOVERING_INTERRUPTED_SESSION" in (data/"steamplay-intel-run.log").read_text()
        print("INTEL_RUNNER_VULKAN_INTERRUPTED_SESSION_OK")
        print("INTEL_RUNNER_VULKAN_OVERLAY_RESTORE_OK")
        print("INTEL_RUNNER_GRAPHICS_SELECTION_OK")
        print("INTEL_RUNNER_NATIVE_PROCESS_RETIREMENT_OK")
        print("INTEL_RUNNER_CONCURRENT_INSTALLERS_OK")
        print("INTEL_RUNNER_PREFIX_REUSE_OK")
        print("INTEL_RUNNER_DELAYED_REGISTRY_OK")
        print("INTEL_RUNNER_STDOUT_AND_EXIT_STATUS_OK")
        print("INTEL_RUNNER_GAME_CANCELLATION_OK")

if __name__=="__main__":
    check(Path(sys.argv[1]))
