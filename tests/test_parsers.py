import json
import unittest

from hwqa import parsers, units
from hwqa.demo import DMIDECODE, LSPCI


class MemoryParser(unittest.TestCase):
    def test_slot_count_ignores_volatile_and_cache_size_lines(self):
        parsed = parsers.parse_dmidecode_memory(DMIDECODE)
        self.assertEqual(parsed["total_slots"], 2)
        self.assertEqual([s["size_bytes"] for s in parsed["slots"]], [16 * units.GIB, None])
        self.assertEqual(parsed["max_capacity_bytes"], 64 * units.GIB)

    def test_multiple_arrays_are_summed_and_non_system_arrays_ignored(self):
        array = "Handle 1\nPhysical Memory Array\n\tUse: {}\n\tMaximum Capacity: 32 GB\n\n"
        text = array.format("System Memory") * 2 + array.format("Flash Memory")
        self.assertEqual(parsers.parse_dmidecode_memory(text)["max_capacity_bytes"], 64 * units.GIB)

    def test_soldered_and_placeholder_values(self):
        text = ("Handle 1\nMemory Device\n\tSize: 8192 MB\n\tForm Factor: Row Of Chips\n"
                "\tManufacturer: Not Specified\n")
        slot = parsers.parse_dmidecode_memory(text)["slots"][0]
        self.assertTrue(slot["soldered"])
        self.assertIsNone(slot["manufacturer"])

    def test_no_smbios(self):
        self.assertIsNone(parsers.parse_dmidecode_memory("# No SMBIOS nor DMI entry point found, sorry."))


class OtherParsers(unittest.TestCase):
    def test_lsblk_old_string_format(self):
        text = json.dumps({"blockdevices": [{"name": "sda", "type": "disk", "size": "1000", "rota": "0", "rm": "0"}]})
        self.assertEqual(parsers.parse_lsblk(text)[0]["size"], 1000)
        self.assertFalse(parsers.parse_lsblk(text)[0]["rotational"])

    def test_lscpu_nested_output(self):
        text = json.dumps({"lscpu": [{"field": "Vendor ID:", "data": "x", "children": [
            {"field": "Model name:", "data": "CPU 9000"}]}]})
        self.assertEqual(parsers.parse_lscpu(text)["Model name"], "CPU 9000")

    def test_lspci_records(self):
        self.assertEqual([r["Driver"] for r in parsers.parse_lspci(LSPCI)], ["i915", "nvidia"])

    def test_terminal_escapes_are_stripped_and_length_capped(self):
        value = parsers.clean("evil\x1b[2J\x07" + "a" * 500)
        self.assertNotIn("\x1b", value)
        self.assertLessEqual(len(value), parsers.MAX_FIELD)

    def test_units(self):
        self.assertEqual(units.ram(16 * units.GIB), "16 GB")
        self.assertEqual(units.disk(512110190592), "512.1 GB")
        self.assertIsNone(units.parse_size("No Module Installed"))
