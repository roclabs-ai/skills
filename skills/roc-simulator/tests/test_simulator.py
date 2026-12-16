"""Run offline tests with unittest. ROC_SIM_TEST_BINARY explicitly enables live virtual ports."""
import io
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import runtime
import scenarios

BINARY = os.environ.get("ROC_SIM_TEST_BINARY")


class Contracts(unittest.TestCase):
    def test_locate(self):
        with tempfile.TemporaryDirectory() as folder:
            client = Path(folder) / "联调 空格/iot-client"
            for f in ("cmd/iot-client/main.go", "internal/server/boards.go"):
                (client / f).parent.mkdir(parents=True)
                (client / f).touch()
            with self.assertRaises(RuntimeError):
                runtime.locate(folder)
            (client / "go.mod").write_text("module github.com/roc-workspace/roc-simulator/iot-client\ngo 1.27.3")
            for root in (client, client.parent):
                self.assertEqual(runtime.locate(root), client.resolve())

    def test_partial_start_unwinds_only_owned_devices(self):
        api = Mock()
        api.call.side_effect = [{}, RuntimeError("busy"), {}]
        with self.assertRaisesRegex(RuntimeError, "busy"), runtime.devices(api, ["commercial", "nayax"]):
            self.fail()
        self.assertEqual([x.args[0] for x in api.call.call_args_list],
                         [runtime.COMMERCIAL + "/start", "/cash/nayax/start", runtime.COMMERCIAL + "/stop"])
        self.assertEqual(api.call.call_args_list[0].args[1], {})

    def test_conflict_and_physical_modes(self):
        api = Mock()
        for options in (["coin", "coin-local"], ["gpio"], ["screen"]):
            with self.assertRaises(RuntimeError), runtime.devices(api, options):
                self.fail()
        api.call.assert_not_called()
        for path in ("/dev/ttyUSB0", "/dev/cu.usbserial", "/dev/pts/../ttyS0"):
            with self.assertRaises(RuntimeError):
                scenarios.virtual_port(path)

    def test_address(self):
        for address in ("http://localhost:123", "https://example.org", "http://127.0.0.1:1/x", ""):
            with self.assertRaises(RuntimeError):
                runtime.API(address, Mock())

    def test_segmented_reports_and_corruption(self):
        class Partial(io.BytesIO):
            def read(self, n):
                return super().read(min(n, 2))

        body = bytes.fromhex("a55a03010905000000010001")
        # The tool's short example must not count as a full six-byte tank report.
        good = scenarios.mdb(bytes.fromhex("a55a0301090600000001000100").hex())
        with patch("select.select", return_value=([1], [], [])):
            self.assertEqual(len(scenarios.read_board(Partial(good), "heater")), 6)
            for data in (scenarios.mdb(body.hex()), good[:-1] + bytes([good[-1] ^ 1]), good[:4]):
                with self.assertRaises(RuntimeError):
                    scenarios.read_board(Partial(data), "heater")
            with self.assertRaises(RuntimeError):
                scenarios.read_board(Partial(good), "control")

    def test_coin_local_os(self):
        import simulator
        with patch.object(sys, "platform", "linux"), patch.object(sys, "argv", ["sim", "run", "coin-local"]), \
                patch.object(sys, "stderr", io.StringIO()) as err, self.assertRaises(SystemExit):
            simulator.main()
        self.assertIn("requires macOS", err.getvalue())

    def test_cash_record_fields(self):
        data = bytes.fromhex("11 01 00 02 58 00 03 e8 00 00 00 00 01 2c 01")
        self.assertEqual(scenarios.decode_cash_record(data),
                         dict(sequence=17, recordType=1, paidAmount=600, cashInserted=1000, waterValue=300))
        with self.assertRaises(RuntimeError):
            scenarios.decode_cash_record(data[:-1])
        with self.assertRaises(RuntimeError):
            scenarios.decode_cash_record(data[:1] + bytes([2]) + data[2:])

    def test_vectors(self):
        self.assertEqual(scenarios.lft_frame(9, 1).hex(), "72720109010b0d0a")
        self.assertEqual(scenarios.mdb("01 03 00 00 00 0A").hex(), "01030000000ac5cd")


@unittest.skipUnless(BINARY, "Set ROC_SIM_TEST_BINARY to a trusted simulator binary")
class Live(unittest.TestCase):
    def command(self, *args):
        return [sys.executable, str(SCRIPTS / "simulator.py"), "--binary", BINARY, *args]

    def invoke(self, *args, success=True):
        with subprocess.Popen(self.command(*args), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                out, err = proc.communicate(timeout=45)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.communicate(timeout=15)
                raise
            self.assertEqual(proc.returncode == 0, success, err)
            return json.loads(out if success else err)

    def test_smoke_and_decode(self):
        self.assertGreaterEqual(len(self.invoke("smoke")["checks"]), 8)
        self.assertIn("calibration", str(self.invoke("parse", "72 72 01 09 01 0B 0D 0A")["frames"]))
        self.assertFalse(self.invoke("parse", "zz", success=False)["success"])
        self.assertIn(101, [m["id"] for m in self.invoke("models")["models"]])

    def test_run_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            sentinel = Path(folder) / "dev/tnt0"
            sentinel.parent.mkdir()
            sentinel.symlink_to("keep-this-broken-link")
            with subprocess.Popen(self.command("run", "commercial", "lft", "nayax"),
                                  stdout=subprocess.PIPE, text=True, env=dict(os.environ, HOME=folder)) as proc:
                try:
                    with selectors.DefaultSelector() as poll:
                        poll.register(proc.stdout, selectors.EVENT_READ)
                        self.assertTrue(poll.select(15))
                    info = json.loads(proc.stdout.readline())
                    home = Path(info["home"])
                    self.assertTrue((home / "dev/tnt0").is_symlink())
                    self.assertTrue(info["devices"]["nayax"]["Port"])
                    self.assertTrue(info["devices"]["lft"]["port"])
                finally:
                    proc.terminate()
                    proc.wait(timeout=12)
                self.assertEqual(proc.returncode, 0)
                self.assertFalse(home.exists())
                self.assertEqual(os.readlink(sentinel), "keep-this-broken-link")


if __name__ == "__main__":
    unittest.main()
