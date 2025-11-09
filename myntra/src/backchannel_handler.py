"""
Backchannel detection and handling for Indian conversational patterns
Compatible with LiveKit 1.2.3
"""

import os  # For environment variable configuration
import time
import re
import logging
import asyncio  # Required for async UI notifications
import unicodedata  # For Unicode-aware punctuation removal
from typing import Set, Optional, Dict
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger(__name__)

# Comprehensive backchannel patterns (dual-script)
BACKCHANNEL_PATTERNS: Set[str] = {
    # Devanagari script
    'हाँ', 'हां', 'जी', 'जी हाँ', 'जी हां',
    'अच्छा', 'अच्छी', 'ठीक है', 'ठीक', 
    'सही है', 'सही', 'शी है', 'शी',
    'बिल्कुल', 'ज़रूर', 'जरूर',
    'समझा', 'समझी', 'समझ गया', 'समझ गई',
    'हम्म', 'हूं', 'उह हु',
    
    # Romanized Hindi
    'ha', 'haan', 'han', 'haa',
    'ji', 'jee', 'ji ha', 'ji haan',
    'acha', 'achha', 'accha', 'achaa',
    'theek hai', 'thik hai', 'theek', 'thik', 'theekhe',
    'shi hai', 'sahi hai', 'sahi', 'shi',
    'bilkul', 'zaroor', 'zarur',
    'samjha', 'samjhi', 'samajh gaya', 'samajh gayi',
    
    # English affirmations (removed ambiguous 'right' and 'fine')
    'okay', 'ok', 'yes', 'yeah', 'yep', 'yup', 'ya',
    'correct', 'sure', 'alright',
    
    # Devanagari "okay" variants
    'ओके',      # Devanagari "okay"
    'ओके जी',   # "okay ji" in Devanagari  
    'ओकी',      # Alternative spelling
    
    # Non-lexical
    'hmm', 'hmmm', 'mmm', 'mm', 'uh huh', 'aha',
    'ha ha', 'haha', 'hehe',
    
    # Negatives (for confirmation handling)
    'नहीं', 'नही', 'ना', 'नेही',
    'nahi', 'nahin', 'nai', 'na', 'no', 'nope'
}

# v10.0 Constants - Fixed contradictions (ChatGPT approved)
# Singles like 'ha' and 'ji' are AMBIGUOUS - require compound forms for explicit
EXPLICIT_YES: Set[str] = {
    # Compound affirmatives (explicitly clear)
    'ji haan', 'ji han', 'ji ha', 'jee haan',
    'haan ji', 'haanji', 'hanji', 'han ji',
    'yes ji', 'yes sir', 'yes maam', 'yes please',
    'ok ji', 'okay ji', 'ok sir', 'okay sir',
    'जी हाँ', 'जी हां', 'हाँ जी', 'हां जी',
    'ओके जी',
    
    # Clear single words (NOT ambiguous)
    'yes', 'yeah', 'yep', 'yup',
    'haan', 'okay',  # Note: "okay" is explicit while "ok" is ambiguous
    
    # Contextual affirmatives
    'theek hai', 'thik hai', 'theekhe', 'thik he',
    'ठीक है',
    'sahi hai', 'shi hai', 'सही है',
    
    # Strong affirmatives
    'bilkul', 'zaroor', 'zarur', 'pakka', 'definitely', 'sure',
    'बिल्कुल', 'ज़रूर', 'जरूर', 'पक्का'
}

EXPLICIT_NO: Set[str] = {
    # Single word negatives
    'nahi', 'nahin', 'nai', 'na', 'no', 'nope', 'nah',
    'नहीं', 'नही', 'ना', 'नेही',
    
    # Compound negatives
    'nahi ji', 'nahin ji', 'nai ji', 'na ji',
    'no ji', 'no sir', 'no maam',
    'नहीं जी', 'ना जी',
    
    # Strong negatives
    'bilkul nahi', 'kabhi nahi', 'not at all',
    'बिल्कुल नहीं', 'कभी नहीं'
}

# Ambiguous singles that need reconfirmation
# v10.0: 'ha' and 'ji' are now ONLY here, removed from EXPLICIT_YES
AMBIGUOUS_SINGLES: Set[str] = {'ok', 'ji', 'ha', 'k', 'g', 'hmm'}

# Question patterns for confirmation detection
CONFIRMATION_PATTERNS = [
    # Hindi patterns
    r'[Kk]ya\s+.+\s+hai\s*\?',          # Kya yeh sahi hai?
    r'[Kk]ya\s+.+\s+hain\s*\?',         # Kya ye orders hain?
    r'[Tt]heek\s+hai\s*\?',             # Theek hai?
    r'[Ss]ahi\s+hai\s*\?',              # Sahi hai?
    
    # English patterns
    r'[Ii]s\s+this\s+.+\?',             # Is this correct?
    r'[Ii]s\s+that\s+.+\?',             # Is that right?
    r'[Aa]re\s+you\s+.+\?',             # Are you asking about?
    r'[Dd]o\s+you\s+.+\?',              # Do you mean?
    r'.+\s+correct\s*\?',                # Is that correct?
    r'.+\s+right\s*\?',                  # Right?
    
    # Transfer confirmations
    r'[Ss]hould\s+I\s+.+\?',             # Should I transfer?
    r'[Mm]ain\s+.+\s+kar\s+doon\s*\?',   # Main connect kar doon?
    r'[Cc]an\s+I\s+.+\?',                # Can I help?
]

def normalize_text_for_matching(text: str) -> str:
    """
    Normalize text by removing all punctuation (including Devanagari)
    This is critical for pattern matching
    """
    # Unicode-aware punctuation removal
    # Remove all characters in punctuation categories
    normalized = ''.join(
        char for char in text 
        if not unicodedata.category(char).startswith('P')
    )
    
    # Also remove specific Devanagari marks that might not be categorized as punctuation
    additional_marks = '।॥॰'  # Danda, double danda, abbreviation sign
    for mark in additional_marks:
        normalized = normalized.replace(mark, '')
    
    return normalized.strip().lower()

@dataclass
class BackchannelState:
    """v10.0 State - exactly 5 core timing fields"""
    
    # Core timing fields (5 only for v10.0)
    pending_question: bool = False           # Set at detection
    awaiting_confirmation: bool = False      # Set at TTS start
    question_asked_time: Optional[float] = None  # Set at TTS end (monotonic)
    pending_confirmation: Optional[str] = None   # Holds early yes/no
    tts_playing: bool = False                    # Track playback state
    
    # Basic tracking
    agent_speaking: bool = False
    agent_speech_start: Optional[float] = None
    last_agent_text: str = ""
    question_type: Optional[str] = None  # 'yes_no', 'transfer', 'verification'
    current_tts_id: Optional[str] = None  # Correlation ID for TTS events
    
    # Recent activity
    last_user_transcript: str = ""
    last_user_time: Optional[float] = None
    last_classification: Optional[str] = None
    
    # Metrics
    backchannel_count: int = 0
    response_count: int = 0
    pre_speech_catches: int = 0    # Count of pre-speech gap filters
    playback_catches: int = 0       # Count of playback phase filters
    
    # VAD spike compensation (added by VAD metrics when needed)
    vad_spike_compensation: float = 0.0
    
    def reset_confirmation(self):
        """Reset confirmation state - used on interruption"""
        self.pending_question = False
        self.awaiting_confirmation = False
        self.question_asked_time = None
        self.pending_confirmation = None
        self.tts_playing = False
        self.current_tts_id = None
        self.question_type = None

class BackchannelHandler:
    """
    Handles backchannel detection and classification for Indian speech patterns
    v10.0: TTS-driven state machine implementation
    """
    
    def __init__(self, room=None):
        """
        Initialize backchannel handler
        
        Args:
            room: LiveKit room reference for UI notifications
        """
        self.state = BackchannelState()
        self.room = room
        self.confirmation_timeout = 2.0  # CHANGED from 3.0 to 2.0 for consistency
        
        # v10.0: TTS heartbeat and detection time tracking
        self._tts_correlation_counter = 0
        self._last_tts_event_time: float = 0.0
        self._question_detected_time: float = 0.0
        
        # VAD metrics (will be initialized separately if needed)
        self.vad_metrics = None
        
        logger.info("BackchannelHandler initialized (v10.0)")
    
    def on_agent_state_changed(self, new_state: str):
        """
        Fallback when TTS events don't work - v10.0 implementation
        
        Args:
            new_state: 'speaking', 'listening', 'thinking', etc.
        """
        prev_state = getattr(self.state, 'agent_state', 'unknown')
        self.state.agent_state = new_state
        
        logger.info(f"[FALLBACK] Agent state: {prev_state} -> {new_state}")
        
        if new_state == 'speaking':
            self.state.agent_speaking = True
            self.state.agent_speech_start = time.monotonic()
            
            # FALLBACK: Start confirmation window if we have a pending question
            if self.state.pending_question and not self.state.awaiting_confirmation:
                logger.warning("[FALLBACK] No TTS start event received, using agent state='speaking'")
                self.state.awaiting_confirmation = True
                self.state.question_asked_time = None
                self.state.tts_playing = True
                # Generate fallback correlation ID
                self.state.current_tts_id = f"fallback_{int(time.monotonic()*1000)}"
                
        elif new_state == 'listening':
            self.state.agent_speaking = False
            
            # FALLBACK: Estimate playback end if we're still waiting
            if self.state.awaiting_confirmation and self.state.question_asked_time is None:
                # Conservative: Add 2.0s from now
                FALLBACK_TTS_BUFFER_S = float(os.getenv('FALLBACK_TTS_BUFFER_S', '2.0'))
                self.state.question_asked_time = time.monotonic() + FALLBACK_TTS_BUFFER_S
                self.state.tts_playing = False
                logger.warning(f"[FALLBACK] No TTS end event, estimated playback end +{FALLBACK_TTS_BUFFER_S}s")
                logger.warning(f"[FALLBACK] question_asked_time set to {self.state.question_asked_time:.3f}")
                
        elif new_state == 'idle':
            # Agent is idle - clear any pending states
            if self.state.awaiting_confirmation:
                logger.warning("[FALLBACK] Agent idle while awaiting confirmation, resetting")
                self.state.reset_confirmation()
    
    def on_conversation_item_added(self, item: Dict):
        """
        Detect questions but DON'T set awaiting_confirmation yet (v10.0)
        
        Args:
            item: Conversation item with 'role' and 'content'
        """
        if item.get('role') == 'assistant':
            content = item.get('content', '')
            self.state.last_agent_text = content
            
            # Check for confirmation questions
            if self._is_confirmation_question(content):
                # CRITICAL: Do NOT set awaiting_confirmation here!
                self.state.pending_question = True
                self.state.question_type = self._classify_question(content)
                # Track when question was detected for fallback logic
                self._question_detected_time = time.monotonic()
                # Generate correlation ID for this TTS
                self._tts_correlation_counter += 1
                self.state.current_tts_id = f"tts_{self._tts_correlation_counter}_{int(time.monotonic()*1000)}"
                logger.info(f"Question detected: {self.state.question_type}, pending TTS, correlation_id={self.state.current_tts_id}")
    
    def on_tts_playback_started(self, tts_id: Optional[str] = None):
        """NOW we start waiting for confirmation (v10.0)"""
        # Update TTS heartbeat for fallback detection
        self._last_tts_event_time = time.monotonic()
        
        # Verify correlation ID matches if provided
        if tts_id and self.state.current_tts_id != tts_id:
            logger.warning(f"[TTS] ID mismatch: expected {self.state.current_tts_id}, got {tts_id}")
            
        if self.state.pending_question:
            self.state.awaiting_confirmation = True
            self.state.question_asked_time = None  # Not set until TTS ends
            self.state.pending_question = False
            self.state.tts_playing = True
            logger.info(f"[TTS] Playback started, awaiting_confirmation=True, tts_id={tts_id or self.state.current_tts_id}")

    def on_tts_playback_completed(self, tts_id: Optional[str] = None):
        """User can now safely confirm (v10.0)"""
        # Update TTS heartbeat for fallback detection
        self._last_tts_event_time = time.monotonic()
        
        # Verify correlation ID matches if provided
        if tts_id and self.state.current_tts_id != tts_id:
            logger.warning(f"[TTS] ID mismatch: expected {self.state.current_tts_id}, got {tts_id}")
            
        if self.state.awaiting_confirmation and self.state.question_asked_time is None:
            self.state.question_asked_time = time.monotonic()  # Use monotonic for timing
            self.state.tts_playing = False
            logger.info(f"[TTS] Playback completed, question_asked_time={self.state.question_asked_time:.3f}, tts_id={tts_id or self.state.current_tts_id}")
            
            # If we held a pending confirmation, re-evaluate it now
            if self.state.pending_confirmation:
                logger.info(f"[TTS] Re-evaluating held confirmation: '{self.state.pending_confirmation}'")
                # Will be processed in next user input

    def on_playback_interrupted(self, tts_id: Optional[str] = None):
        """Handle TTS interruption - reset state (v10.0)"""
        # Update TTS heartbeat for fallback detection
        self._last_tts_event_time = time.monotonic()
        
        if self.state.awaiting_confirmation or self.state.tts_playing:
            logger.warning(f"[TTS] Playback interrupted, clearing state, tts_id={tts_id}")
            self.state.reset_confirmation()

    # --- Compatibility helpers expected by agent code ---
    def _check_pending_confirmation(self) -> None:
        """Compatibility no-op: legacy hook to re-evaluate held confirmation.
        Current classifier re-evaluates on next user input; nothing to do here."""
        return None

    def get_reconfirmation_prompt(self) -> Optional[str]:
        """Return any reconfirmation prompt set during pre-speech/playback filtering.
        Clears the stored prompt after reading to avoid repeats."""
        prompt = getattr(self.state, 'reconfirmation_prompt', None)
        # Clear after reading
        if hasattr(self.state, 'reconfirmation_prompt'):
            try:
                delattr(self.state, 'reconfirmation_prompt')
            except Exception:
                self.state.reconfirmation_prompt = None
        return prompt
    
    def classify_transcript(self, transcript: str, is_final: bool) -> Dict:
        """
        Classify user transcript as backchannel or response
        
        Args:
            transcript: User's transcribed speech
            is_final: Whether this is final transcript
            
        Returns:
            Classification result with type and confidence
        """
        # Only process final transcripts
        if not is_final:
            return {'type': 'interim', 'process': False}
        
        # Update state
        self.state.last_user_transcript = transcript
        self.state.last_user_time = time.time()
        
        # CRITICAL: Use normalized text for word count
        normalized = normalize_text_for_matching(transcript)  # Use global helper
        words = normalized.split()
        word_count = len(words)  # Count from normalized text
        
        # Check confirmation timeout
        if self.state.awaiting_confirmation:
            if self.state.question_asked_time and (time.time() - self.state.question_asked_time > self.confirmation_timeout):
                self.state.reset_confirmation()
        
        # Classification logic (pass normalized text)
        classification = self._perform_classification(normalized, word_count)
        
        # Log decision with word count
        logger.info(
            f"Transcript: '{transcript}' | "
            f"Normalized: '{normalized}' | "
            f"Words: {word_count} | "  # ADD word count to log
            f"Classification: {classification['type']} | "
            f"Agent speaking: {self.state.agent_speaking} | "
            f"Awaiting confirmation: {self.state.awaiting_confirmation}"
        )
        
        # Update metrics
        if classification['type'] == 'backchannel':
            self.state.backchannel_count += 1
        elif classification['type'] == 'response':
            self.state.response_count += 1
            self.state.reset_confirmation()
        
        self.state.last_classification = classification['type']
        
        # Send UI notification if backchannel
        if classification['type'] == 'backchannel' and self.room:
            asyncio.create_task(self._notify_ui_backchannel(transcript))
        
        return classification
    
    def _perform_classification(self, normalized: str, word_count: int) -> Dict:
        """
        v10.0 Classification with TTS-driven protection
        CRITICAL: normalized text is already lowercase and punctuation-free
        CRITICAL: word_count is from normalized text
        """
        # Configuration
        PRE_SPEECH_MIN_WORDS = 2  # Filter utterances ≤2 words during pre-speech gap
        TRANSITION_BUFFER_MS = int(os.getenv('TRANSITION_BUFFER_MS', '500'))
        CONFIRMATION_WINDOW_MS = int(os.getenv('CONFIRMATION_WINDOW_MS', '2000'))
        
        # Check backchannel patterns
        is_backchannel_match = self._matches_backchannel(normalized)
        normalized_spaces = ' '.join(normalized.split())
        
        # ========== PHASE 1: PRE-SPEECH GAP PROTECTION (TTS playing, not yet complete) ==========
        if self.state.awaiting_confirmation and self.state.question_asked_time is None:
            # We're in the dangerous pre-speech gap!
            if word_count <= PRE_SPEECH_MIN_WORDS:  # Filter ≤2 words
                # Check if it's explicit yes/no to hold for later
                # Note: Singles like 'ha', 'ji' are NOT in EXPLICIT_YES anymore
                if normalized_spaces in EXPLICIT_YES or normalized_spaces in EXPLICIT_NO:
                    self.state.pending_confirmation = normalized_spaces
                    self.state.pre_speech_catches += 1
                    logger.info(f"[PRE-SPEECH INTERCEPTED] Holding explicit: '{normalized_spaces}'")
                elif normalized_spaces in AMBIGUOUS_SINGLES:
                    # Singles are ambiguous - just filter as backchannel
                    self.state.pre_speech_catches += 1
                    logger.info(f"[PRE-SPEECH INTERCEPTED] Ambiguous single: '{normalized_spaces}'")
                    
                # Always return backchannel during pre-speech gap
                return {
                    'type': 'backchannel',
                    'reason': 'pre_speech_gap',
                    'confidence': 0.99,
                    'held_for_later': normalized_spaces if normalized_spaces in (EXPLICIT_YES | EXPLICIT_NO) else None
                }
        
        # ========== PHASE 2: TRANSITION BUFFER (just after TTS completes) ==========
        if self.state.awaiting_confirmation and self.state.question_asked_time:
            time_since = time.monotonic() - self.state.question_asked_time
            
            # 500ms buffer after playback completes
            if time_since < (TRANSITION_BUFFER_MS / 1000.0):
                logger.debug(f"[TRANSITION BUFFER] {time_since*1000:.0f}ms since TTS end, filtering")
                return {
                    'type': 'backchannel',
                    'reason': 'transition_buffer',
                    'confidence': 0.95,
                    'time_remaining_ms': TRANSITION_BUFFER_MS - (time_since * 1000)
                }
            
            # ========== PHASE 3: SAFE CONFIRMATION WINDOW (after transition buffer) ==========
            if time_since < (CONFIRMATION_WINDOW_MS / 1000.0):
                # Now safe to accept confirmations
                if normalized_spaces in EXPLICIT_YES:
                    self.state.response_count += 1
                    logger.info(f"[CONFIRMATION ACCEPTED] YES: '{normalized_spaces}' at {time_since*1000:.0f}ms")
                    return {
                        'type': 'response',
                        'reason': 'confirmation_yes',
                        'confidence': 0.95,
                        'timing_ms': time_since * 1000
                    }
                elif normalized_spaces in EXPLICIT_NO:
                    self.state.response_count += 1
                    logger.info(f"[CONFIRMATION ACCEPTED] NO: '{normalized_spaces}' at {time_since*1000:.0f}ms")
                    return {
                        'type': 'response',
                        'reason': 'confirmation_no',
                        'confidence': 0.95,
                        'timing_ms': time_since * 1000
                    }
                elif normalized_spaces in AMBIGUOUS_SINGLES:
                    # Singles need clarification even in safe window
                    logger.info(f"[AMBIGUOUS] Single '{normalized_spaces}' needs clarification")
                    return {
                        'type': 'backchannel',
                        'reason': 'ambiguous_single',
                        'confidence': 0.70,
                        'needs_clarification': True
                    }
            else:
                # Confirmation window expired
                logger.info(f"[WINDOW EXPIRED] After {time_since:.1f}s, treating as regular input")
                self.state.reset_confirmation()
        
        # ========== PHASE 4: NORMAL CLASSIFICATION (no pending confirmation) ==========
        if word_count <= 2 and normalized_spaces in AMBIGUOUS_SINGLES:
            self.state.backchannel_count += 1
            return {
                'type': 'backchannel',
                'reason': 'general_backchannel',
                'confidence': 0.75
            }
        
        # Default: treat as response
        self.state.response_count += 1
        return {
            'type': 'response',
            'reason': 'general_response',
            'confidence': 0.60
        }
    
    def _matches_backchannel(self, text: str) -> bool:
        """
        Check if text matches backchannel patterns
        CRITICAL: Normalize text first to handle punctuation
        """
        # Use the global normalization function
        normalized = normalize_text_for_matching(text)
        
        # Direct match on normalized text
        if normalized in BACKCHANNEL_PATTERNS:
            return True
        
        # Check each word (also normalized)
        words = normalized.split()
        for word in words:
            if word in BACKCHANNEL_PATTERNS:
                return True
        
        # Check multi-word phrases
        for pattern in BACKCHANNEL_PATTERNS:
            if ' ' in pattern:  # Multi-word pattern
                if pattern in normalized:
                    return True
        
        return False
    
    def _is_confirmation_question(self, text: str) -> bool:
        """Check if agent text contains confirmation question"""
        for pattern in CONFIRMATION_PATTERNS:
            if re.search(pattern, text):
                return True
        return text.rstrip().endswith('?')
    
    def _classify_question(self, text: str) -> str:
        """Classify type of question"""
        text_lower = text.lower()
        
        if any(word in text_lower for word in ['transfer', 'connect', 'specialist']):
            return 'transfer'
        elif any(word in text_lower for word in ['correct', 'right', 'sahi', 'theek']):
            return 'verification'
        else:
            return 'yes_no'
    
    async def _notify_ui_backchannel(self, transcript: str):
        """Send backchannel notification to UI"""
        try:
            if self.room and hasattr(self.room, 'local_participant'):
                import json
                data = json.dumps({
                    'type': 'backchannel_detected',
                    'transcript': transcript,
                    'timestamp': time.time()
                }).encode('utf-8')
                
                await self.room.local_participant.publish_data(
                    payload=data,
                    reliable=True
                )
        except Exception as e:
            logger.debug(f"UI notification failed: {e}")
    
    def get_metrics(self) -> Dict:
        """Get handler metrics"""
        return {
            'backchannel_count': self.state.backchannel_count,
            'response_count': self.state.response_count,
            'total_processed': self.state.backchannel_count + self.state.response_count,
            'pre_speech_catches': self.state.pre_speech_catches,
            'playback_catches': self.state.playback_catches
        }
    
    def _should_use_fallback(self) -> bool:
        """Determine if fallback mechanism should be activated (v10.0)"""
        # Check if we haven't received TTS events for a while
        last_tts_event_time = getattr(self, '_last_tts_event_time', 0)
        time_since_tts = time.monotonic() - last_tts_event_time
        
        # Use fallback if no TTS events for 5 seconds
        if time_since_tts > 5.0:
            logger.info(f"[FALLBACK] No TTS events for {time_since_tts:.1f}s, activating fallback")
            return True
        
        # Also check if we've been waiting too long
        if self.state.pending_question:
            # Default to 0 so we get large pending_time if not set
            question_detected_time = getattr(self, '_question_detected_time', 0)
            if question_detected_time > 0:  # Only check if we have a valid detection time
                pending_time = time.monotonic() - question_detected_time
                if pending_time > 3.0:  # Question pending for >3s without TTS
                    logger.info(f"[FALLBACK] Question pending for {pending_time:.1f}s without TTS, activating fallback")
                    return True
        
        return False
    
    def on_vad_measurement(self, latency_ms: float):
        """Called when VAD latency is measured (v10.0)"""
        if self.vad_metrics:
            self.vad_metrics.record(latency_ms)
    
    def cleanup(self):
        """Called at session end (v10.0)"""
        if self.vad_metrics:
            self.vad_metrics.report_session_end()
