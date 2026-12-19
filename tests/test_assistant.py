"""Knowledge retrieval, authorization and local model protocol."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.assistant import ask, retrieve
from tests import test_api


class RetrievalTests(TestCase):
    def test_topics(self):
        for question, topic in [
            ("VPN keeps timing out", "vpn"), ("forgot password", "access"),
            ("attach a screenshot", "files"), ("high priority deadline", "sla"),
            ("printer offline", "printer"), ("wifi", "wifi"), ("phishing", "phishing"),
            ("laptop battery", "power"), ("Excel crashes", "software"),
            ("reopen a closed ticket", "workflow")
        ]:
            with self.subTest(question=question):
                self.assertEqual(retrieve(question)["id"], topic)

    @patch.dict(os.environ, {"HELPDESK_OLLAMA_MODEL": "test-local"})
    @patch("app.assistant.HTTPConnection")
    def test_generation_and_failure(self, connection):
        client = connection.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"message":{"content":"Check the VPN profile."}}'
        result = ask("VPN timeout")
        self.assertEqual(result["mode"], "generated")
        self.assertEqual(result["source"]["id"], "vpn")
        payload = json.loads(client.request.call_args.args[2])
        self.assertEqual(json.loads(payload["messages"][1]["content"])["article"], result["source"])
        self.assertFalse(payload["stream"])
        response.read.return_value = b'{"message":{"content":"NO_ANSWER"}}'
        self.assertEqual(ask("VPN timeout")["mode"], "unmatched")
        response.read.return_value = b'bad json'
        self.assertEqual(ask("VPN timeout")["mode"], "fallback")
        client.request.side_effect = TimeoutError()
        self.assertEqual(ask("VPN timeout")["mode"], "fallback")

    @patch.dict(os.environ, {"HELPDESK_OLLAMA_MODEL": "test-local"})
    @patch("app.assistant.generate")
    def test_unrelated_question_skips_model(self, generate):
        self.assertEqual(ask("baking sourdough bread")["mode"], "unmatched")
        generate.assert_not_called()


@patch.dict(os.environ, {"HELPDESK_OLLAMA_MODEL": ""})
class AssistantAPITests(TestCase):
    setUp = test_api.ServiceDeskTests.setUp

    def test_scoped_article_and_no_writes(self):
        path = "/api/assistant"
        data = {"question": "VPN timeout"}
        with TestClient(self.app, headers=test_api.HEADERS) as anonymous:
            self.assertEqual(anonymous.post(path,json=data).status_code,401)
        self.assertEqual(self.u.post(path,json=data,headers={"X-Helpdesk-Request":""}).status_code,403)
        for question in ["   ", "a"*601]:
            self.assertEqual(self.u.post(path,json={"question":question}).status_code,422)
        for client in (self.a,self.e,self.u):
            result = client.post(path,json=data).json()
            self.assertEqual(result["mode"], "article")
            self.assertEqual(result["answer"], result["source"]["body"])
        self.assertEqual(self.a.get("/api/tickets").json()["total"],0)
