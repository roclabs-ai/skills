#!/usr/bin/env python3
"""Exercise ADB deployment quoting and atomic remote staging with a fake adb."""

from __future__ import print_function

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile


from project_test_paths import ROOT, SCRIPTS, SKILL
SCRIPT = os.path.join(ROOT, str(SCRIPTS), "deploy-adb.sh")
STACK_SCRIPT = os.path.join(ROOT, str(SCRIPTS), "deploy-stack-adb.sh")


def check_generated_passwords(script, base_environment, temp_dir, log):
    """A device without passwords gets unique ones, recorded before install."""
    chip = "20681d9801040a5000005c0000000000"
    record = os.path.join(temp_dir, "records", "device-passwords.csv")
    capture = os.path.join(temp_dir, "pushed-passwords.thp")
    scratch = os.path.join(temp_dir, "tmp")
    os.mkdir(scratch)
    environment = dict(base_environment)
    environment.pop("PASSWORD_FILE", None)
    environment.update({"FAKE_PASSWORD_STATE": "missing", "FAKE_CHIP_ID": chip,
                        "PASSWORD_RECORD": record, "ADB_CAPTURE": capture, "TMPDIR": scratch})
    with open(log, "w"):
        pass
    subprocess.check_call([script], cwd=temp_dir, env=environment, stdout=subprocess.DEVNULL)
    with open(record) as stream:
        rows = [line.strip().split(",") for line in stream if line.strip()]
    if len(rows) != 2 or rows[1][0] != chip:
        raise AssertionError("generated passwords were not recorded by chip id")
    with open(capture) as stream:
        lines = [line.strip() for line in stream if line.strip()]
    _magic, iterations, salt = lines[0].split(",")
    for password, line in zip(rows[1][2:], lines[1:]):
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(salt), int(iterations)).hex()
        if line.split(",")[1] != digest:
            raise AssertionError("installed password file does not match the record")
    with open(log) as stream:
        if "passwords.thp.new" not in stream.read():
            raise AssertionError("generated password file was not pushed to the device")
    if os.listdir(scratch):
        raise AssertionError("generated password file was left on the host: %r" % os.listdir(scratch))

    # A blank or zero chip id must stop the install before anything is pushed.
    environment["FAKE_CHIP_ID"] = "0" * 32
    with open(log, "w"):
        pass
    if subprocess.call([script], cwd=temp_dir, env=environment,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
        raise AssertionError("install must fail when the chip id is invalid")
    with open(log) as stream:
        calls = stream.read()
    if "passwords.thp.new" in calls or "restart" in calls or "wash-panel.new" in calls:
        raise AssertionError("invalid chip id still installed passwords, the app, or restarted it")


def main():
    temp_dir = os.path.realpath(tempfile.mkdtemp(prefix="wash-panel-deploy-test-"))
    try:
        adb = os.path.join(temp_dir, "adb")
        artifact = os.path.join(temp_dir, "wash-panel")
        log = os.path.join(temp_dir, "adb.log")
        with open(adb, "w") as stream:
            stream.write("#!/bin/sh\n")
            stream.write("printf '%s\\n' \"$*\" >> \"$ADB_LOG\"\n")
            stream.write("case \" $* \" in *' get-state '*) echo device ;; esac\n")
            # Password provisioning: report the configured remote state and chip
            # id, and keep a copy of any pushed password file for inspection.
            stream.write("case \"$*\" in *'then echo current'*) echo \"${FAKE_PASSWORD_STATE:-current}\" ;; esac\n")
            stream.write("case \"$*\" in *sunxi_serial*) echo \"$FAKE_CHIP_ID\" ;; esac\n")
            stream.write("case \"$*\" in *' push '*passwords.thp.new) [ -z \"$ADB_CAPTURE\" ] || cp \"$4\" \"$ADB_CAPTURE\" ;; esac\n")
            stream.write("case \"$*\" in *\" shell test -f '\"*\"/modbus.conf'\") [ -f \"$ADB_MODBUS_CAPTURE\" ]; exit $? ;; esac\n")
            stream.write("case \"$*\" in *' push '*modbus.conf.new) cp \"$4\" \"$ADB_MODBUS_CAPTURE\" ;; esac\n")
            stream.write("exit 0\n")
        os.chmod(adb, 0o700)
        with open(artifact, "wb") as stream:
            stream.write(b"fixture")

        environment = os.environ.copy()
        environment["PATH"] = temp_dir + os.pathsep + environment.get("PATH", "")
        environment["ADB_LOG"] = log
        environment["ADB_MODBUS_CAPTURE"] = os.path.join(temp_dir, "device-modbus.conf")
        environment["ADB_SERIAL"] = "fixture-device"
        environment["REMOTE_DIR"] = "/tmp/wash deploy"
        subprocess.check_call([SCRIPT, artifact], cwd=temp_dir, env=environment)
        with open(log, "r") as stream:
            calls = [line.rstrip("\n") for line in stream]

        staging = "/tmp/wash deploy/.wash-panel.new"
        target = "/tmp/wash deploy/wash-panel"
        if not any("push %s %s" % (artifact, staging) in call for call in calls):
            raise AssertionError("artifact was not pushed to the remote staging path: %r" % calls)
        if not any("chmod 700 '%s' && mv -f '%s' '%s'" %
                   (staging, staging, target) in call for call in calls):
            raise AssertionError("remote staging file was not atomically installed: %r" % calls)
        if any("push %s %s" % (artifact, target) in call for call in calls):
            raise AssertionError("deployment overwrote the live executable directly")
        if not all(call.startswith("-s fixture-device ") for call in calls):
            raise AssertionError("ADB serial was not applied consistently")

        with open(log, "w"):
            pass
        environment["REMOTE_DIR"] = "/tmp/wash stack"
        environment["WASH_ARTIFACT"] = artifact
        subprocess.check_call([STACK_SCRIPT], cwd=temp_dir, env=environment)
        with open(log, "r") as stream:
            stack_calls = [line.rstrip("\n") for line in stream]

        if any("tunnel-web" in call or "web/" in call or "run-web.sh" in call for call in stack_calls):
            raise AssertionError("deployment still includes the removed Web gateway")

        expected_installs = [
            (artifact, "/tmp/wash stack/.wash-panel.new", "/tmp/wash stack/wash-panel", "700"),
        ]
        expected_installs.extend([
            (os.path.join(ROOT, str(SCRIPTS), name), "/tmp/wash stack/." + name + ".new",
             "/tmp/wash stack/" + name, "700")
            for name in ("run-device.sh", "run-stack.sh")
        ])
        for source, staging_path, target_path, mode in expected_installs:
            if not any("push %s %s" % (source, staging_path) in call for call in stack_calls):
                raise AssertionError("stack asset was not staged: %r" % ((source, staging_path),))
            command = "chmod '%s' '%s' && mv -f '%s' '%s'" % (
                mode, staging_path, staging_path, target_path)
            if not any(command in call for call in stack_calls):
                raise AssertionError("stack asset was not atomically installed: %r" % (target_path,))
        if any("run-stack.sh'" in call and "shell" in call and "chmod" not in call and
               "mv -f" not in call for call in stack_calls):
            raise AssertionError("stack deployment unexpectedly started the runtime")
        if not all(call.startswith("-s fixture-device ") for call in stack_calls):
            raise AssertionError("stack deployment did not apply ADB serial consistently")

        # A clean HMI-only bundle must also satisfy persistent installation.
        # Every device command is handled by the fake adb above.
        bundle = os.path.join(temp_dir, "bundle")
        assets = [
            "Makefile", "config/product-profile.json", str(SCRIPTS / "project-root.sh"),
            "build/wash-panel", "config/modbus-runtime.conf",
            str(SCRIPTS / "run-device.sh"), str(SCRIPTS / "run-stack.sh"),
            str(SCRIPTS / "wash-panel-init.sh"), str(SCRIPTS / "legacy-restart-wrapper.sh"),
            str(SCRIPTS / "install-persistent-adb.sh"), str(SCRIPTS / "hash_wash_passwords.py"),
            str(SCRIPTS / "deploy-adb.sh"), str(SCRIPTS / "deploy-stack-adb.sh"),
        ]
        for asset in assets:
            destination = os.path.join(bundle, asset)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            if asset == "build/wash-panel":
                shutil.copyfile(artifact, destination)
            else:
                shutil.copy2(os.path.join(ROOT, asset), destination)
        skill_link = os.path.join(temp_dir, "linked-skill")
        os.symlink(os.path.join(bundle, str(SKILL)), skill_link)
        # Defaults must use the copied checkout through a Skill symlink as well.
        # The caller remains outside that checkout.
        if os.path.exists(os.path.join(bundle, "scripts")):
            raise AssertionError("fixture unexpectedly contains the old script directory")
        with open(log, "w"):
            pass
        subprocess.check_call([os.path.join(skill_link, "scripts", "deploy-adb.sh")],
                              cwd=temp_dir, env=environment)
        with open(log) as stream:
            default_calls = stream.read()
        if "push %s /tmp/wash stack/.wash-panel.new" % os.path.join(bundle, "build", "wash-panel") not in default_calls:
            raise AssertionError("default artifact did not resolve from the script's checkout")

        # Explicit relative paths retain caller-relative interpretation.
        with open(log, "w"):
            pass
        subprocess.check_call([SCRIPT, "wash-panel"], cwd=temp_dir, env=environment)
        with open(log) as stream:
            relative_calls = stream.read()
        if "push wash-panel /tmp/wash stack/.wash-panel.new" not in relative_calls:
            raise AssertionError("explicit relative artifact did not resolve from caller cwd")

        with open(log, "w"):
            pass
        environment.pop("WASH_ARTIFACT", None)
        subprocess.check_call([os.path.join(skill_link, "scripts", "deploy-stack-adb.sh")],
                              cwd=temp_dir, env=environment)
        with open(log) as stream:
            default_stack_calls = stream.read()
        for source, remote in ((os.path.join(bundle, "build", "wash-panel"), "wash-panel"),
                               (os.path.join(bundle, str(SCRIPTS), "run-device.sh"), "run-device.sh"),
                               (os.path.join(bundle, str(SCRIPTS), "run-stack.sh"), "run-stack.sh")):
            if "push %s /tmp/wash stack/.%s.new" % (source, remote) not in default_stack_calls:
                raise AssertionError("default stack asset did not resolve from copied checkout: " + source)

        with open(log, "w"):
            pass
        environment["PASSWORD_FILE"] = artifact
        environment["APP_DIR"] = "/opt/wash fixture"
        environment["STATE_DIR"] = "/opt/separate state"
        environment["CONFIG_DIR"] = "/etc/wash fixture"
        subprocess.check_call([os.path.join(skill_link, "scripts", "install-persistent-adb.sh")],
                              cwd=temp_dir, env=environment)
        with open(log) as stream:
            persistent_calls = stream.read()
        if any(value in persistent_calls for value in
               ("tunnel-web", "run-web.sh", "/web/", "TUNNEL_WEB_")):
            raise AssertionError("persistent install still requires Web assets")
        if "mkdir -p '/opt/wash fixture' '/opt/separate state'" not in persistent_calls:
            raise AssertionError("persistent install did not create the application directory")
        # Devices installed under the old name must not keep a second autostart
        # entry or a running stack, and their pristine backups keep their names.
        for expected in ('"S99tunnel-hmi"', '$0 != "tunnel-hmi"', "'/etc/init.d/tunnel-hmi' stop",
                         "/tmp/tunnel-hmi-stack.pid", "load_script.conf.before-tunnel-hmi",
                         "restart.sh.before-tunnel-hmi", "/overlay/tunnel-hmi/"):
            if expected not in persistent_calls:
                raise AssertionError("persistent install lost old-name upgrade handling: " + expected)
        if persistent_calls.find("'/etc/init.d/tunnel-hmi' stop") > persistent_calls.find("/etc/init.d/wash-panel' restart"):
            raise AssertionError("old tunnel-hmi stack must stop before wash-panel restarts")

        for source, target in ((os.path.join(bundle, "build", "wash-panel"), "/opt/wash fixture/wash-panel"),
                               (os.path.join(bundle, "config", "modbus-runtime.conf"), "/etc/wash fixture/modbus.conf"),
                               (os.path.join(bundle, str(SCRIPTS), "run-device.sh"), "/opt/wash fixture/run-device.sh"),
                               (os.path.join(bundle, str(SCRIPTS), "run-stack.sh"), "/opt/wash fixture/run-stack.sh"),
                               (os.path.join(bundle, str(SCRIPTS), "wash-panel-init.sh"), "/etc/init.d/wash-panel"),
                               (os.path.join(bundle, str(SCRIPTS), "legacy-restart-wrapper.sh"), "/opt/lft-water-screen/bin/restart.sh")):
            if "push %s %s.new" % (source, target) not in persistent_calls:
                raise AssertionError("persistent asset source or remote location changed: " + target)

        with open(environment["ADB_MODBUS_CAPTURE"]) as stream:
            installed_config = stream.read()
        with open(os.path.join(bundle, "config", "modbus-runtime.conf")) as stream:
            if installed_config != stream.read():
                raise AssertionError("first install did not create the default Modbus config")
        configured = "device=/dev/ttyS4\nbaud=9600\nslave=2\n"
        with open(environment["ADB_MODBUS_CAPTURE"], "w") as stream:
            stream.write(configured)
        with open(log, "w"):
            pass
        subprocess.check_call([os.path.join(skill_link, "scripts", "install-persistent-adb.sh")],
                              cwd=temp_dir, env=environment, stdout=subprocess.DEVNULL)
        with open(environment["ADB_MODBUS_CAPTURE"]) as stream:
            if stream.read() != configured:
                raise AssertionError("upgrade replaced the device's existing Modbus config")
        with open(log) as stream:
            if "modbus.conf.new" in stream.read():
                raise AssertionError("upgrade staged a replacement for the existing Modbus config")

        check_generated_passwords(os.path.join(skill_link, "scripts", "install-persistent-adb.sh"),
                                  environment, temp_dir, log)
        print("all ADB deployment script tests passed")
        return 0
    finally:
        shutil.rmtree(temp_dir)


if __name__ == "__main__":
    sys.exit(main())
