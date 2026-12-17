"""python -m unittest discover tests     (no camera needed)"""
import hashlib
import os
import unittest
import zipfile

RUNTIME = ("ControlServiceLayer.dll", "NkdPTP.dll", "NkRoyalmile.dll", "dnssd.dll",
           "DC_PTP_Config.config", "MaidLayer.config", "RangeValue.config")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Package(unittest.TestCase):
    def test_ready_made_program_matches_the_source(self):
        """If this fails, run build.ps1 -Package and commit bin/nikcam.zip."""
        with open(os.path.join(ROOT, "camera", "nikcam.cpp"), "rb") as f:
            source = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()
        with zipfile.ZipFile(os.path.join(ROOT, "bin", "nikcam.zip")) as z:
            names = {n.replace("\\", "/") for n in z.namelist() if not n.endswith(("/", "\\"))}
            self.assertEqual(names, {"nikcam.exe", "nikcam.source.sha256", "NOTICE.md"} | {"nikon/" + f for f in RUNTIME})
            self.assertEqual(z.read("nikcam.source.sha256").decode(), source)


if __name__ == "__main__":
    unittest.main()
