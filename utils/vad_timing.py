# vad_timing.py - Voice Activity Detection based timing for accurate latency measurement
import time
import numpy as np
from typing import Optional
import logging

logger = logging.getLogger(__name__)

class VADTimingTracker:
    """Track voice activity and measure true end-to-end latency"""
    
    def __init__(self, session_id: str, silence_threshold: float = 300.0, silence_duration: float = 0.5):
        """
        Initialize VAD timing tracker
        
        Args:
            session_id: Unique session identifier
            silence_threshold: Audio energy threshold below which is considered silence
            silence_duration: How long silence must last to consider speech ended (seconds)
        """
        self.session_id = session_id
        self.silence_threshold = silence_threshold
        self.silence_duration = silence_duration
        
        # User voice tracking
        self.user_speaking = False
        self.user_last_voice_time: Optional[float] = None
        self.user_speech_end_time: Optional[float] = None
        
        # Agent voice tracking  
        self.agent_speaking = False
        self.agent_first_voice_time: Optional[float] = None
        
        # Timing state
        self.awaiting_response = False
        self.cycle_count = 0
        
        logger.info(f"[VAD-TIMING] Initialized for session {session_id}")
    
    def process_user_audio(self, audio_data: bytes) -> Optional[str]:
        """
        Process user audio to detect voice activity
        
        Returns:
            "speech_started", "speech_ended", or None
        """
        # Convert audio to numpy array
        audio_array = np.frombuffer(audio_data, dtype=np.int16)
        energy = np.sqrt(np.mean(audio_array.astype(np.float32) ** 2))
        
        # use a monotonic clock for duration measurements
        current_time = time.perf_counter()
        
        if energy > self.silence_threshold:
            # Voice detected
            self.user_last_voice_time = current_time
            
            if not self.user_speaking:
                self.user_speaking = True
                self.user_speech_end_time = None  # Reset end time
                logger.debug(f"[VAD-TIMING] User speech started (energy={energy:.0f})")
                return "speech_started"
                
        else:
            # Silence detected
            if self.user_speaking and self.user_last_voice_time:
                # Check if silence duration exceeded
                silence_time = current_time - self.user_last_voice_time
                
                if silence_time >= self.silence_duration:
                    # User has stopped speaking
                    self.user_speaking = False
                    self.user_speech_end_time = self.user_last_voice_time  # Last voice time is the end
                    self.awaiting_response = True
                    self.cycle_count += 1
                    
                    logger.info(f"[VAD-TIMING] User speech ended - cycle {self.cycle_count}")
                    return "speech_ended"
        
        return None
    
    def process_agent_audio(self, audio_data: bytes) -> Optional[float]:
        """
        Process agent audio to detect first voice and calculate latency
        
        Returns:
            Latency in milliseconds if this is the first agent voice after user speech, None otherwise
        """
        if not self.awaiting_response or not self.user_speech_end_time:
            return None
        
        # Convert audio to numpy array
        audio_array = np.frombuffer(audio_data, dtype=np.int16)
        energy = np.sqrt(np.mean(audio_array.astype(np.float32) ** 2))
        
        if energy > self.silence_threshold:
            # Agent voice detected
            current_time = time.perf_counter()
            
            if not self.agent_speaking:
                self.agent_speaking = True
                self.agent_first_voice_time = current_time
                
                # Calculate latency from user's last word to agent's first word
                latency_ms = (current_time - self.user_speech_end_time) * 1000
                
                logger.info(f"[VAD-TIMING] Agent voice detected (energy={energy:.0f}) - Latency: {latency_ms:.1f}ms (cycle {self.cycle_count})")
                
                # Reset for next cycle
                self.awaiting_response = False
                
                return latency_ms
        else:
            # Agent silence
            if self.agent_speaking:
                self.agent_speaking = False
                logger.debug("[VAD-TIMING] Agent speech ended")
        
        return None
    
    def reset(self):
        """Reset all tracking state"""
        self.user_speaking = False
        self.user_last_voice_time = None
        self.user_speech_end_time = None
        self.agent_speaking = False
        self.agent_first_voice_time = None
        self.awaiting_response = False
        logger.debug("[VAD-TIMING] State reset")
