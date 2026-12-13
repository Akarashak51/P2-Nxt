import http.client
import json
import threading
import unittest
from unittest import mock

from hwqa.assistant import Assistant
from hwqa.demo import DemoHost
from hwqa.host import COMMANDS, Host
from hwqa.llm import OllamaClient
from hwqa.server import SessionStore, make_server
from hwqa.tools import Toolbox


class CommandSafety(unittest.TestCase):
    def test_only_dmidecode_is_privileged_with_fixed_arguments(self):
        privileged = [c for c in COMMANDS.values() if c.privileged]
        self.assertEqual([(c.binary, c.args) for c in privileged], [("dmidecode", ("-t", "memory"))])

    def test_no_shell_clean_environment_and_noninteractive_sudo(self):
        host = Host()
        with mock.patch.object(host, "find_binary", return_value="/usr/sbin/dmidecode"), \
             mock.patch("os.geteuid", return_value=1000, create=True), mock.patch("os.path.exists", return_value=True), \
             mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            host.run("dmidecode_memory")
        argv, options = run.call_args[0][0], run.call_args[1]
        self.assertEqual(argv, ["/usr/bin/sudo", "-n", "/usr/sbin/dmidecode", "-t", "memory"])
        self.assertIs(options["shell"], False)
        self.assertNotIn("LD_PRELOAD", options["env"])

    def test_unknown_tool_is_rejected(self):
        result = Toolbox(DemoHost()).call("run_command('dmidecode; rm -rf /')")
        self.assertFalse(result.ok)
        self.assertIn("rejected", result.note)

    def test_remote_model_server_is_refused(self):
        for url in ("http://example.com:11434", "https://127.0.0.1", "http://127.0.0.1.evil.test"):
            with self.assertRaises(ValueError):
                OllamaClient(url)


class SessionMemory(unittest.TestCase):
    def test_lru_is_bounded_and_ignores_client_chosen_ids(self):
        store = SessionStore(capacity=2)
        first = store.get("attacker-picked")[0]
        self.assertNotEqual(first, "attacker-picked")
        store.get("")
        store.get(first)          # touch: now most recent
        store.get("")             # evicts the other one
        self.assertEqual(len(store), 2)
        self.assertEqual(store.get(first)[0], first)


class WebServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server(Assistant(Toolbox(DemoHost())), "rules", 0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        result = response.status, response.read(), dict(response.getheaders())
        connection.close()
        return result

    def post(self, payload, **headers):
        headers = {"Content-Type": "application/json", **headers}
        return self.request("POST", "/api/chat", payload, **headers)

    def test_chat_and_follow_up_share_a_session(self):
        status, body, _ = self.post(json.dumps({"message": "how much ram do I have"}))
        first = json.loads(body)
        self.assertEqual(status, 200)
        self.assertIn("16 GB", first["text"])
        _, body, _ = self.post(json.dumps({"message": "how fast is it?", "session_id": first["session_id"]}))
        self.assertIn("5200 MT/s", json.loads(body)["text"])

    def test_pages_and_snapshot(self):
        status, _, headers = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        status, body, _ = self.request("GET", "/api/snapshot")
        self.assertTrue(json.loads(body)["demo"])

    def test_attacks_are_refused(self):
        ok = json.dumps({"message": "hi"})
        self.assertEqual(self.request("GET", "/api/snapshot", Host="evil.test")[0], 403)
        self.assertEqual(self.post(ok, Origin="http://evil.test")[0], 403)
        self.assertEqual(self.post(ok, **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post("x" * 5000)[0], 400)
        self.assertEqual(self.post("[1]")[0], 400)
        self.assertEqual(self.post('{"message": 5}')[0], 400)
        self.assertEqual(self.request("GET", "/../cli.py")[0], 404)
