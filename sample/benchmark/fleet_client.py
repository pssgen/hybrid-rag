"""Client for the Atlas Fleet Manager API."""
import time

DEFAULT_TIMEOUT = 15


def backoff_delay(attempt, base=0.5, limit=30):
    """Exponential backoff in seconds, capped at limit."""
    return min(base * 2 ** attempt, limit)


class FleetClient:
    """Sends jobs to robots."""

    def __init__(self, url, token):
        self.url = url
        self.token = token

    def assign_job(self, robot_id, job, priority=5):
        """Queue a job for one robot. Priority runs from 1 (urgent) to 9."""
        return self._post(f"/robots/{robot_id}/jobs", {"job": job, "priority": priority})
