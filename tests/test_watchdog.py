from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.agent import AriAgent
from ari_agent.config import AgentConfig
from ari_agent.models import PlanStep, TaskPlan
from ari_agent.watchdog import JobWatchdog


class WatchdogTest(unittest.TestCase):
    def test_watchdog_recovers_stale_job_and_marks_it_due(self) -> None:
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
                        steps=[PlanStep(id="step-1", title="First", objective="First step", command="pwd")],
                    )
                },
            )()
            job = agent.create_job("Inspect workspace")
            agent.store.update_job(job.id, status="running", current_step_index=0, touch_heartbeat=True)
            stale_time = (agent.store.get_job(job.id).last_heartbeat_at or 0) - 10
            with agent.store._connect() as connection:
                connection.execute("UPDATE jobs SET last_heartbeat_at = ? WHERE id = ?", (stale_time, job.id))

            watchdog = JobWatchdog(agent.store, stale_after_sec=1, sleep_fn=lambda sec: None)
            report = watchdog.inspect(due_limit=10)

            self.assertEqual(len(report.recovered_jobs), 1)
            self.assertEqual(report.recovered_jobs[0].id, job.id)
            self.assertTrue(any(item.id == job.id for item in report.due_jobs))
            recovered_job = agent.store.get_job(job.id)
            self.assertEqual(recovered_job.status, "queued")
            self.assertEqual(recovered_job.metadata.get("resume_reason"), "stale_heartbeat")


if __name__ == "__main__":
    unittest.main()
