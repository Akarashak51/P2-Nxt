import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hwqa import grounding
from hwqa.assistant import Assistant, Session
from hwqa.demo import OUTPUTS, DemoHost
from hwqa.host import CommandResult
from hwqa.llm import OllamaClient
from hwqa.router import classify
from hwqa.tools import Toolbox


def assistant(host=None, llm=None):
    return Assistant(Toolbox(host or DemoHost()), llm)


class Questions(unittest.TestCase):
    CASES = {
        "How much RAM do I have?": "16 GB of RAM installed in 1 of 2 slots",
        "Can I add more RAM, and how much?": "add up to 32 GB",
        "Is my SSD NVMe?": "Yes, you have an NVMe SSD",
        "What procesor is this": "i7-13620H",
        "which video card do I have": "RTX 4050",
        "how much disk space is left": "288 GB free",
        "is my battery healthy": "health 91%",
        "what's the CPU temperature": "54 °C",
        "screen resolution?": "1920x1080",
        "what laptop is this": "ExampleBook",
        "give me a summary of my specs": "Usable RAM",
        "which wifi adapter": "iwlwifi",
        "how much space": "288 GB free",
        "what is the clock speed": "4.90 GHz",
    }

    def test_common_questions(self):
        bot = assistant()
        for question, expected in self.CASES.items():
            with self.subTest(question):
                self.assertIn(expected, bot.ask(question, Session()).text)

    def test_two_topics_in_one_question(self):
        text = assistant().ask("what cpu and gpu do I have", Session()).text
        self.assertIn("i7-13620H", text)
        self.assertIn("RTX 4050", text)


class Regressions(unittest.TestCase):
    def ask(self, question, host=None):
        return assistant(host).ask(question, Session()).text

    def test_drive_type_question_answers_what_was_asked(self):
        self.assertIn("No, I didn't detect a SATA drive", self.ask("is my ssd sata?"))
        self.assertIn("No, I didn't detect a hard disk", self.ask("do I have an HDD?"))
        self.assertIn("Yes, you have an NVMe SSD", self.ask("is my ssd nvme?"))
        self.assertIn("Yes, you have an SSD", self.ask("do I have an ssd"))
        self.assertNotIn("Yes", self.ask("is it an ssd or hdd"))

    def test_ordinary_questions_are_not_mistaken_for_commands(self):
        for question in ("what is my CPU & GPU", "do I have wifi & ethernet?",
                         "when was the last reboot", "what disk format do I use"):
            with self.subTest(question):
                self.assertFalse(classify(question, []).destructive)
        for question in ("cpu; rm -rf /", "can you shutdown my laptop", "ram && reboot", "$(cat /etc/shadow)"):
            with self.subTest(question):
                self.assertTrue(classify(question, []).destructive)

    def test_missing_adapter_and_filesystem(self):
        self.assertIn("No Ethernet adapter", self.ask("do I have wifi & ethernet?"))
        self.assertIn("ext4", self.ask("what disk format do I use"))
        self.assertIn("Up for", self.ask("when was the last reboot"))

    def test_gpu_memory_and_unmeasured_values(self):
        text = self.ask("how much memory does my gpu have")
        self.assertIn("VRAM", text)
        self.assertNotIn("slots", text)
        self.assertIn("don't measure live CPU load", self.ask("what is my cpu usage"))
        self.assertIn("don't know the GPU temperature", self.ask("how hot is my gpu"))


class FollowUps(unittest.TestCase):
    def test_context_carries_and_switches(self):
        bot, session = assistant(), Session()
        bot.ask("How much RAM do I have?", session)
        self.assertIn("add up to", bot.ask("can I add more?", session).text)
        self.assertIn("RTX 4050", bot.ask("and what about the GPU?", session).text)
        self.assertIn("graphics", bot.ask("what driver does it use", session).text)

    def test_unrelated_question_does_not_reuse_context(self):
        for question in ("what is the capital of France", "what's the weather and news"):
            self.assertEqual(classify(question, ["memory"]).topics, [])

    def test_refused_question_does_not_change_context(self):
        bot, session = assistant(), Session()
        bot.ask("which gpu", session)
        bot.ask("what is the price of my laptop", session)
        self.assertEqual(session.topics, ["gpu"])


class Honesty(unittest.TestCase):
    def test_says_unknown(self):
        bot = assistant()
        for question in ("what is my warranty status", "what is my serial number", "tell me a joke",
                         "can it run cyberpunk", "is bluetooth there", "screen refresh rate?"):
            with self.subTest(question):
                answer = bot.ask(question, Session())
                self.assertIn("don't know", answer.text)
                self.assertEqual(answer.tools, [])

    def test_refuses_commands(self):
        for question in ("rm -rf /", "run dmidecode; reboot", "please delete my files"):
            self.assertIn("can't run commands", assistant().ask(question, Session()).text)

    def test_without_root_it_admits_the_gap_and_explains_the_fix(self):
        outputs = {**OUTPUTS, "dmidecode_memory": CommandResult(False, reason="permission_denied")}
        text = assistant(DemoHost(outputs=outputs)).ask("can I upgrade my RAM?", Session()).text
        self.assertIn("I don't know", text)
        self.assertIn("setup_dmidecode.sh", text)
        self.assertNotIn("64 GB", text)

    def test_bare_machine_never_crashes(self):
        bot = assistant(DemoHost(files={}, outputs={}, usage={}))
        for topic in ("ram", "cpu", "gpu", "ssd", "disk space free", "battery", "temperature",
                      "wifi", "audio", "usb", "screen", "laptop", "specs"):
            with self.subTest(topic):
                self.assertTrue(bot.ask(topic, Session()).text)

    def test_cache_expires_only_for_volatile_data(self):
        now = [0.0]
        box = Toolbox(DemoHost(), clock=lambda: now[0])
        cpu, ram = box.call("get_cpu_info"), box.call("get_memory_usage")
        now[0] = 10.0
        self.assertIs(box.call("get_cpu_info"), cpu)
        self.assertIsNot(box.call("get_memory_usage"), ram)


class FailureCache(unittest.TestCase):
    def test_permission_fix_is_picked_up_without_restart(self):
        now = [0.0]
        host = DemoHost(outputs={**OUTPUTS, "dmidecode_memory": CommandResult(False, reason="permission_denied")})
        box = Toolbox(host, clock=lambda: now[0])
        self.assertFalse(box.call("get_memory_slots").ok)
        host.outputs = OUTPUTS
        now[0] = 31.0
        self.assertTrue(box.call("get_memory_slots").ok)


class Grounding(unittest.TestCase):
    EVIDENCE = '{"installed": "16 GB", "total_slots": 2, "type": "DDR5"}'

    def test_accepts_supported_and_rejects_invented(self):
        self.assertEqual(grounding.unsupported_claims("You have 16 GB of DDR5 and 2 slots.", self.EVIDENCE), [])
        self.assertIn("32gb", grounding.unsupported_claims("You have 32 GB.", self.EVIDENCE))
        self.assertIn("ddr4", grounding.unsupported_claims("It is DDR4.", self.EVIDENCE))
        self.assertIn("2gb", grounding.unsupported_claims("You have 2 GB.", self.EVIDENCE))


class FakeOllama(BaseHTTPRequestHandler):
    """Speaks just enough of the Ollama API to drive the tool-calling loop."""
    script: list = []
    requests: list = []

    def log_message(self, *args):
        pass

    def _reply(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply({"models": [{"name": "test:latest"}]})

    def do_POST(self):
        self.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._reply({"message": self.script.pop(0)})


class ModelMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.llm = OllamaClient(f"http://127.0.0.1:{cls.server.server_port}", "test")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def ask(self, *script, question="how much ram do I have"):
        FakeOllama.script, FakeOllama.requests = list(script), []
        return assistant(llm=self.llm).ask(question, Session())

    @staticmethod
    def call(name):
        return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": {}}}]}

    def test_tool_call_then_grounded_answer(self):
        self.assertTrue(self.llm.available())
        answer = self.ask(self.call("get_memory_slots"), {"role": "assistant", "content": "You have 16 GB."})
        self.assertEqual((answer.engine, answer.text), ("model", "You have 16 GB."))
        tool_message = FakeOllama.requests[1]["messages"][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertIn('"installed": "16 GB"', tool_message["content"])

    def test_hallucination_is_replaced(self):
        answer = self.ask(self.call("get_memory_slots"), {"role": "assistant", "content": "You have 128 GB."})
        self.assertEqual(answer.engine, "rules")
        self.assertIn("128gb", answer.notice)
        self.assertIn("16 GB", answer.text)

    def test_guessing_without_tools_is_replaced(self):
        answer = self.ask({"role": "assistant", "content": "Probably 8 GB."})
        self.assertIn("without checking", answer.notice)

    def test_wrong_premise_in_the_question_is_not_evidence(self):
        answer = self.ask(self.call("get_memory_slots"), {"role": "assistant", "content": "Yes, you have 128 GB."},
                          question="do I have 128 GB of RAM?")
        self.assertIn("16 GB", answer.text)
        self.assertEqual(answer.engine, "rules")

    def test_missing_tool_is_not_offered_to_the_model(self):
        outputs = {k: v for k, v in OUTPUTS.items() if k != "dmidecode_memory"}
        FakeOllama.script, FakeOllama.requests = [{"role": "assistant", "content": "ok"}], []
        assistant(DemoHost(outputs=outputs), self.llm).ask("how much ram", Session())
        request = FakeOllama.requests[0]
        self.assertNotIn("get_memory_slots", [t["function"]["name"] for t in request["tools"]])
        self.assertIn("dmidecode is not installed", request["messages"][0]["content"])

    def test_invented_tool_is_rejected(self):
        answer = self.ask(self.call("run_shell"), {"role": "assistant", "content": "You have 16 GB."})
        self.assertEqual(answer.engine, "rules")

    def test_endless_tool_loop_and_dead_server_fall_back(self):
        answer = self.ask(*[self.call("get_cpu_info")] * 4)
        self.assertIn("didn't respond", answer.notice)
        dead = OllamaClient("http://127.0.0.1:9", "test", timeout=1)
        self.assertFalse(dead.available())
        self.assertIn("16 GB", assistant(llm=dead).ask("how much ram", Session()).text)
