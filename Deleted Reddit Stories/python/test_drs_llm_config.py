import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

_SYSTEM_BREAKERS = Path(__file__).resolve().parents[2]
if str(_SYSTEM_BREAKERS) not in sys.path:
    sys.path.insert(0, str(_SYSTEM_BREAKERS))

import drs_llm_config


class DRSLLMConfigTests(unittest.TestCase):
    def test_configuration_forces_custom_gemma_endpoint(self):
        env = {
            "LLM_PROVIDER": "bonsai",
            "LLM_LOCAL_PROVIDER": "bonsai",
            "LLM_MODEL": "bonsai-27b-q1_0",
            "LLM_BASE_URL": "http://127.0.0.1:8081/v1/chat/completions",
            "Bonsai_PIPELINE_CONTEXT": "75000",
        }
        config = drs_llm_config.configure_drs_llm(env)
        self.assertEqual(config["provider"], "llamacpp")
        self.assertEqual(config["model"], "gemma4-uncensored-drs")
        self.assertEqual(config["base_url"], "http://127.0.0.1:8083/v1")
        self.assertEqual(config["context"], "16384")
        self.assertEqual(env["LLM_PROVIDER"], "llamacpp")
        self.assertEqual(env["LLM_LOCAL_PROVIDER"], "llamacpp")
        self.assertEqual(env["LLM_MODEL"], config["model"])
        self.assertEqual(env["LLM_BASE_URL"], drs_llm_config.DRS_LLM_API_BASE)
        self.assertEqual(config["completion_url"], drs_llm_config.DRS_LLM_BASE_URL)
        self.assertEqual(env["DRS_LLM_ENFORCE"], "1")
        self.assertEqual(env["DRS_LLM_PINNED_MODEL"], config["model"])
        self.assertNotIn("Bonsai_PIPELINE_CONTEXT", env)

    def test_shared_adapter_posts_to_custom_gemma_and_never_calls_bonsai(self):
        from local_llm import text

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

        messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
        request_capture = {}

        def fake_urlopen(request, timeout):
            request_capture["url"] = request.full_url
            request_capture["body"] = json.loads(request.data.decode())
            request_capture["timeout"] = timeout
            return Response()

        with mock.patch.dict(os.environ, {
            "LLM_LOCAL_PROVIDER": "llamacpp",
            "LLM_PROVIDER": "llamacpp",
            "LLM_MODEL": drs_llm_config.DRS_LLM_MODEL,
            "LLM_BASE_URL": drs_llm_config.DRS_LLM_API_BASE,
        }, clear=False), mock.patch("local_llm.bonsai_chat", side_effect=AssertionError("Bonsai called")), \
             mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(text(messages, max_tokens=17, temperature=0.1), "ok")

        self.assertEqual(request_capture["url"], drs_llm_config.DRS_LLM_BASE_URL)
        self.assertEqual(request_capture["body"]["model"], drs_llm_config.DRS_LLM_MODEL)
        self.assertEqual(request_capture["body"]["messages"], messages)
        self.assertEqual(request_capture["body"]["max_tokens"], 17)

    def test_all_adaptive_prompts_limit_new_profanity_to_emphasis(self):
        from drs_system_prompts import _PROFILES, _STORY_KIND_OVERLAYS, build_prompt

        self.assertTrue(_PROFILES)
        for task in _PROFILES:
            prompt = build_prompt(task, "task text")
            self.assertIn("only for emphasis", prompt["system"].lower(), task)
            self.assertIn("never add profanity merely", prompt["system"].lower(), task)
        for kind in _STORY_KIND_OVERLAYS:
            prompt = build_prompt("story_narration", "task text", story_kind=kind)
            self.assertIn("only for emphasis", prompt["system"].lower(), kind)
    def test_enforcement_refuses_a_bonsai_fallback(self):
        from local_llm import text
        env = {
            "LLM_PROVIDER": "bonsai",
            "LLM_LOCAL_PROVIDER": "bonsai",
            "LLM_MODEL": "bonsai-27b-q1_0",
            "LLM_BASE_URL": "http://127.0.0.1:8081/v1",
            "DRS_LLM_ENFORCE": "1",
            "DRS_LLM_PINNED_MODEL": drs_llm_config.DRS_LLM_MODEL,
            "DRS_LLM_PINNED_API_BASE": drs_llm_config.DRS_LLM_API_BASE,
        }
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch("local_llm.bonsai_chat", side_effect=AssertionError("Bonsai called")):
            with self.assertRaisesRegex(RuntimeError, "pinned to llamacpp"):
                text([{"role": "user", "content": "must not route"}])

    def test_synctoon_provider_alias_uses_custom_drs_gemma_model(self):
        import importlib.util
        import sys
        from pathlib import Path
        core_path = _SYSTEM_BREAKERS / "synctoon" / "core"
        if str(core_path) not in sys.path:
            sys.path.insert(0, str(core_path))
        previous_utils = sys.modules.pop("utils", None)
        try:
            spec = importlib.util.spec_from_file_location(
                "drs_synctoon_llm_test", core_path / "brain_requests" / "llm.py")
            synctoon_llm = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(synctoon_llm)
        finally:
            sys.modules.pop("utils", None)
            if previous_utils is not None:
                sys.modules["utils"] = previous_utils
        with mock.patch.dict(os.environ, {}, clear=False):
            drs_llm_config.configure_drs_llm()

            class Response:
                def raise_for_status(self):
                    return None
                def json(self):
                    return {"choices": [{"message": {"content": "OK"}}]}

            with mock.patch.object(synctoon_llm.requests, "post", return_value=Response()) as post:
                self.assertEqual(synctoon_llm.complete("prompt", "system"), "OK")
            self.assertEqual(post.call_args.args[0], drs_llm_config.DRS_LLM_BASE_URL)
            body = post.call_args.kwargs["json"]
            self.assertEqual(body["model"], drs_llm_config.DRS_LLM_MODEL)
            self.assertEqual(body["messages"][0], {"role": "system", "content": "system"})


if __name__ == "__main__":
    unittest.main()
