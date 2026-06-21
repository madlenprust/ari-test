from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.config import AgentConfig
from ari_agent.models import PlanStep, TaskPlan


class StaticPlanner:
    def __init__(self, step: PlanStep) -> None:
        self.step = step

    def create_plan(self, task: str) -> TaskPlan:
        return TaskPlan(task=task, summary=task, steps=[self.step])


class AutonomyTest(unittest.TestCase):
    def test_agent_can_resume_job_from_saved_step_index(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            agent = AriAgent(config, sleep_fn=lambda sec: None)
            agent.initialize()
            agent.planner = type(
                "Planner",
                (),
                {
                    "create_plan": lambda self, task: TaskPlan(
                        task=task,
                        summary=task,
                        steps=[
                            PlanStep(id="step-a", title="First", objective="First step", command="pwd"),
                            PlanStep(id="step-b", title="Second", objective="Second step", command="pwd"),
                        ],
                    )
                },
            )()
            job = agent.create_job("Two-step task")
            agent.store.update_job(job.id, status="running", current_step_index=1)
            agent.store.update_job_step(job.id, 0, status="done", attempt_count=1, last_observation="done")

            seen_steps = []

            def fake_handle_step(task, step, execute):
                seen_steps.append(step.id)
                return "stdout: /tmp/workspace | exit=0", "verified"

            agent._handle_step = fake_handle_step  # type: ignore[method-assign]

            report = agent.execute_job(job.id, execute=True, resolve=False)

            self.assertEqual(report.final_status, "completed")
            self.assertEqual(seen_steps, ["step-b"])
            saved_job = agent.store.get_job(job.id)
            self.assertIsNotNone(saved_job)
            self.assertEqual(saved_job.status, "done")
            self.assertEqual(saved_job.current_step_index, 2)
            self.assertEqual(saved_job.metadata.get("progress", {}).get("phase"), "done")

    def test_agent_requests_user_input_before_execution_when_task_has_placeholders(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            sleeps = []
            config = AgentConfig.from_env(Path(tmp_dir))
            config.autonomous_retry_limit = 3
            config.autonomous_retry_delay_sec = 7
            agent = AriAgent(config, sleep_fn=lambda sec: sleeps.append(sec))
            agent.initialize()
            agent.planner = StaticPlanner(
                PlanStep(
                    id="step-preflight",
                    title="Configure provider",
                    objective="Set OPENAI_API_KEY to <YOUR_API_KEY> and continue",
                )
            )

            report = agent.run("Add provider using <YOUR_API_KEY>", execute=False, resolve=False)

            self.assertEqual(report.final_status, "need_user")
            self.assertEqual(report.attempt_count, 0)
            self.assertEqual(report.retry_count, 0)
            self.assertEqual(report.rethink_count, 0)
            self.assertIn("placeholder", report.need_user_reason.lower())
            self.assertEqual(report.events[-1].status, "need_user")
            self.assertEqual(sleeps, [])

    def test_agent_retries_failed_step_and_recovers(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            sleeps = []
            config = AgentConfig.from_env(Path(tmp_dir))
            config.autonomous_retry_limit = 3
            config.autonomous_retry_delay_sec = 7
            agent = AriAgent(config, sleep_fn=lambda sec: sleeps.append(sec))
            agent.initialize()
            agent.planner = StaticPlanner(
                PlanStep(
                    id="step-1",
                    title="Inspect workspace",
                    objective="Inspect workspace state",
                    command="pwd",
                )
            )

            outcomes = [
                ("execution error: temporary issue", "failed"),
                ("stdout: /tmp/workspace | exit=0", "verified"),
            ]

            def fake_handle_step(task, step, execute):
                return outcomes.pop(0)

            agent._handle_step = fake_handle_step  # type: ignore[method-assign]

            report = agent.run("Inspect workspace", execute=True, resolve=False)

            self.assertEqual(report.final_status, "completed")
            self.assertEqual(report.attempt_count, 2)
            self.assertEqual(report.retry_count, 1)
            self.assertEqual(report.rethink_count, 1)
            self.assertEqual(sleeps, [7])
            self.assertEqual([event.status for event in report.events], ["failed", "rethinking", "retrying", "verified"])

    def test_agent_stops_immediately_when_failure_needs_user_data(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            sleeps = []
            config = AgentConfig.from_env(Path(tmp_dir))
            config.autonomous_retry_limit = 3
            config.autonomous_retry_delay_sec = 11
            agent = AriAgent(config, sleep_fn=lambda sec: sleeps.append(sec))
            agent.initialize()
            agent.planner = StaticPlanner(
                PlanStep(
                    id="step-user-data",
                    title="Connect provider",
                    objective="Connect provider and validate access",
                    command="pwd",
                )
            )
            agent._handle_step = lambda task, step, execute: ("execution error: API key is missing and credentials required", "failed")  # type: ignore[method-assign]

            report = agent.run("Connect paid provider", execute=True, resolve=False)

            self.assertEqual(report.final_status, "need_user")
            self.assertEqual(report.attempt_count, 1)
            self.assertEqual(report.retry_count, 0)
            self.assertEqual(report.rethink_count, 0)
            self.assertIn("missing user", report.need_user_reason.lower())
            self.assertEqual([event.status for event in report.events], ["failed", "need_user"])
            self.assertEqual(sleeps, [])

    def test_agent_returns_to_user_after_three_failed_attempts(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            sleeps = []
            config = AgentConfig.from_env(Path(tmp_dir))
            config.autonomous_retry_limit = 3
            config.autonomous_retry_delay_sec = 11
            agent = AriAgent(config, sleep_fn=lambda sec: sleeps.append(sec))
            agent.initialize()
            agent.planner = StaticPlanner(
                PlanStep(
                    id="step-2",
                    title="Run command",
                    objective="Run command safely",
                    command="pwd",
                )
            )
            agent._handle_step = lambda task, step, execute: ("execution error: still failing", "failed")  # type: ignore[method-assign]

            report = agent.run("Run command", execute=True, resolve=True)

            self.assertEqual(report.final_status, "need_user")
            self.assertEqual(report.attempt_count, 3)
            self.assertEqual(report.retry_count, 2)
            self.assertEqual(report.rethink_count, 2)
            self.assertIn("still failed after 3 attempts", report.need_user_reason)
            self.assertEqual(sleeps, [11, 11])
            self.assertEqual(report.promoted_memories, 0)
            self.assertEqual(report.events[-1].status, "need_user")

    def test_resume_due_jobs_skips_fresh_running_jobs(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.job_stale_after_sec = 180
            agent = AriAgent(config, sleep_fn=lambda sec: None)
            agent.initialize()
            agent.planner = StaticPlanner(
                PlanStep(id="step-1", title="Inspect", objective="Inspect workspace", command="pwd")
            )
            job = agent.create_job("Inspect workspace")
            agent.store.update_job(job.id, status="running", current_step_index=0, touch_heartbeat=True)

            reports = agent.resume_due_jobs(limit=3, execute=True)

            self.assertEqual(reports, [])
            saved_job = agent.store.get_job(job.id)
            self.assertIsNotNone(saved_job)
            self.assertEqual(saved_job.status, "running")

    def test_resume_due_jobs_recovers_stale_running_jobs(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.job_stale_after_sec = 1
            agent = AriAgent(config, sleep_fn=lambda sec: None)
            agent.initialize()
            agent.planner = type(
                "Planner",
                (),
                {
                    "create_plan": lambda self, task: TaskPlan(
                        task=task,
                        summary=task,
                        steps=[
                            PlanStep(id="step-a", title="First", objective="First step", command="pwd"),
                            PlanStep(id="step-b", title="Second", objective="Second step", command="pwd"),
                        ],
                    )
                },
            )()
            job = agent.create_job("Two-step task")
            agent.store.update_job(job.id, status="running", current_step_index=1, touch_heartbeat=True)
            stale_time = (agent.store.get_job(job.id).last_heartbeat_at or 0) - 10
            agent.store.update_job(job.id, metadata={})
            with agent.store._connect() as connection:
                connection.execute("UPDATE jobs SET last_heartbeat_at = ? WHERE id = ?", (stale_time, job.id))

            seen_steps = []

            def fake_handle_step(task, step, execute):
                seen_steps.append(step.id)
                return "stdout: /tmp/workspace | exit=0", "verified"

            agent._handle_step = fake_handle_step  # type: ignore[method-assign]

            reports = agent.resume_due_jobs(limit=3, execute=True)

            self.assertEqual(len(reports), 1)
            resumed_job, report = reports[0]
            self.assertEqual(report.final_status, "completed")
            self.assertEqual(seen_steps, ["step-b"])
            self.assertEqual(resumed_job.metadata.get("resume_reason"), "stale_heartbeat")
            saved_job = agent.store.get_job(job.id)
            self.assertIsNotNone(saved_job)
            self.assertEqual(saved_job.status, "done")

    def test_agent_can_stop_long_running_command_mid_step(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            config = AgentConfig.from_env(Path(tmp_dir))
            config.command_timeout_sec = 5
            agent = AriAgent(config, sleep_fn=lambda sec: None)
            agent.initialize()
            agent.planner = StaticPlanner(
                PlanStep(
                    id="step-stop",
                    title="Wait",
                    objective="Run a long command",
                    command="python3 -c \"import time; time.sleep(2)\"",
                )
            )
            job = agent.create_job("Run a long command")
            report_box = {}

            def run_job():
                report_box["report"] = agent.execute_job(job.id, execute=True, resolve=False)

            thread = threading.Thread(target=run_job)
            thread.start()
            time.sleep(0.3)
            agent.stop_job(job.id)
            thread.join(timeout=4.0)

            self.assertFalse(thread.is_alive())
            report = report_box["report"]
            self.assertEqual(report.final_status, "stopped")
            saved_job = agent.store.get_job(job.id)
            self.assertIsNotNone(saved_job)
            self.assertEqual(saved_job.status, "stopped")


if __name__ == "__main__":
    unittest.main()
