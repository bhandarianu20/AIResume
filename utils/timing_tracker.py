import time
import json
from dataclasses import dataclass, field
from typing import Dict, Optional, Any, List

try:
    # Only available in agent runtime
    from livekit import rtc
except Exception:
    rtc = None  # type: ignore


@dataclass
class TimingEvent:
    name: str
    start_ms: float
    end_ms: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration_ms(self) -> Optional[float]:
        if self.end_ms is None:
            return None
        return max(0.0, self.end_ms - self.start_ms)


class ResponseTimingTracker:
    """Tracks STT → LLM → TTS timings and emits summaries to clients via LiveKit data channel."""

    def __init__(self, session_id: str, room=None):
        self.session_id = session_id
        self.room = room
        self.events: Dict[str, TimingEvent] = {}
        self.response_count = 0

    def _now_ms(self) -> float:
        return time.perf_counter() * 1000.0

    def start_event(self, name: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        self.events[name] = TimingEvent(name=name, start_ms=self._now_ms(), metadata=metadata or {})

    def end_event(self, name: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        ev = self.events.get(name)
        if not ev:
            return
        ev.end_ms = self._now_ms()
        if metadata:
            ev.metadata.update(metadata)

    def _get(self, name: str) -> Optional[TimingEvent]:
        return self.events.get(name)

    def _safe_duration(self, name: str) -> float:
        ev = self._get(name)
        return float(ev.duration_ms) if ev and ev.duration_ms is not None else 0.0

    def _publish(self, payload: Dict[str, Any]) -> None:
        if not self.room:
            return
        try:
            data = json.dumps(payload).encode("utf-8")
            # Best-effort: if rtc is not available, skip publishing
            if hasattr(self.room.local_participant, "publish_data"):
                # Fire and forget async call from sync context
                import asyncio
                async def _async_publish():
                    await self.room.local_participant.publish_data(
                        payload=data,
                        reliable=True  # Use new API parameter instead of DataPacket_Kind
                    )
                asyncio.create_task(_async_publish())
        except Exception:
            # Avoid breaking timing on publish errors
            pass

    def log_response_summary(self) -> None:
        """Compute and publish a response-complete timing summary suitable for the client UI."""
        self.response_count += 1

        full = self._get("full_response")
        e2e_ms = float(full.duration_ms) if full and full.duration_ms is not None else 0.0
        stt_ms = self._safe_duration("stt_processing")
        llm_ms = self._safe_duration("llm_generation")
        tts_ms = self._safe_duration("tts_synthesis")

        payload = {
            "type": "timing",
            "event_type": "response_complete",
            "response_number": self.response_count,
            "metrics": {
                "end_to_end_ms": f"{e2e_ms:.1f}",
                "stt_finalization_ms": f"{stt_ms:.1f}",
                "llm_processing_ms": f"{llm_ms:.1f}",
                "tts_generation_ms": f"{tts_ms:.1f}",
                # Optional extras
                "session_id": self.session_id,
            },
        }

        self._publish(payload)


# Backward-compatible alias for older references
TimingContext = ResponseTimingTracker

