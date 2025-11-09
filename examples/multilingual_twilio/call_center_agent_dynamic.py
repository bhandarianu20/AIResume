# call_center_agent_dynamic.py - Dynamic multi-language switching
import asyncio
import os
import sys
import logging
import time
from pathlib import Path
from dotenv import load_dotenv
from typing import Dict, Any, Optional, List
from livekit.agents import (
    Agent, AgentSession, JobContext, WorkerOptions, cli, function_tool
)
from livekit.plugins import azure, openai, silero
from livekit import rtc
import json
from timing_tracker import ResponseTimingTracker, TimingContext

# Language configuration with auto-detection settings
LANGUAGE_CONFIG = {
    'hi-IN': {
        'name': 'Hinglish/Hindi',
        'azure_voice': 'hi-IN-SwaraNeural',
        'detect_keywords': ['नमस्ते', 'कैसे', 'मैं', 'आप', 'क्या', 'है', 'हैं', 'theek', 'aapka', 'mera', 'kya', 'hai'],
        'greeting': "Namaste! {company} mein aapka swagat hai. Main aapka AI assistant hun. Kaise help kar sakti hun?",
    },
    'pa-IN': {
        'name': 'Punjabi',
        'azure_voice': 'pa-IN-AmritNeural',
        'detect_keywords': ['ਸਤ ਸ੍ਰੀ ਅਕਾਲ', 'sat sri akal', 'ki haal', 'kiddan', 'ਕਿਵੇਂ', 'ਮੈਂ', 'ਤੁਸੀਂ', 'ਕੀ', 'tuhada', 'menu'],
        'greeting': "Sat Sri Akal! {company} vich tuhada swagat hai. Main tuhadi AI assistant han. Kivein madad kar sakdi han?",
    },
    'en-IN': {
        'name': 'English',
        'azure_voice': 'en-IN-NeerjaNeural',
        'detect_keywords': ['hello', 'hi', 'how', 'what', 'please', 'thank', 'need', 'want', 'can', 'will'],
        'greeting': "Hello! Welcome to {company}. I'm your AI assistant. How may I help you today?",
    },
    'ta-IN': {
        'name': 'Tamil',
        'azure_voice': 'ta-IN-PallaviNeural',
        'detect_keywords': ['வணக்கம்', 'vanakkam', 'எப்படி', 'நான்', 'நீங்கள்', 'என்ன', 'eppadi', 'naan', 'neengal'],
        'greeting': "Vanakkam! {company}-kku varaverkirom. Naan ungal AI assistant. Eppadi ungalukku udhavi seiya mudiyum?",
    },
    'te-IN': {
        'name': 'Telugu',
        'azure_voice': 'te-IN-ShrutiNeural',
        'detect_keywords': ['నమస్తే', 'namaste', 'ఎలా', 'నేను', 'మీరు', 'ఏమిటి', 'ela', 'nenu', 'meeru'],
        'greeting': "Namaste! {company} lo meeku swaagatam. Nenu mee AI assistant. Ela sahayam cheyagalanu?",
    },
    'bn-IN': {
        'name': 'Bengali',
        'azure_voice': 'bn-IN-TanishaaNeural',
        'detect_keywords': ['নমস্কার', 'namaskar', 'কিভাবে', 'আমি', 'আপনি', 'কি', 'kivabe', 'ami', 'apni'],
        'greeting': "Namaskar! {company}-e apnake swagat. Ami apnar AI assistant. Kivabe sahajyo korte pari?",
    }
}

# Language detection priority (for ambiguous cases)
LANGUAGE_PRIORITY = ['pa-IN', 'bn-IN', 'ta-IN', 'te-IN', 'hi-IN', 'en-IN']

def setup_logging(level: str = "INFO") -> logging.Logger:
    """Setup production logging with proper formatting"""
    log_level = getattr(logging, level.upper(), logging.INFO)
    
    Path("logs").mkdir(exist_ok=True)
    
    handlers = [logging.StreamHandler(sys.stdout)]
    
    try:
        file_handler = logging.FileHandler('logs/call_center_agent.log', mode='a')
        handlers.append(file_handler)
    except (PermissionError, IOError) as e:
        print(f"Warning: Could not create log file: {e}")
    
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=handlers
    )
    
    return logging.getLogger(__name__)

def load_config() -> None:
    """Load and validate configuration from environment"""
    env_file = os.getenv('ENV_FILE', '.env')
    load_dotenv(env_file)
    
    required_vars = [
        'AZURE_SPEECH_KEY',
        'AZURE_SPEECH_REGION', 
        'AZURE_OPENAI_ENDPOINT',
        'AZURE_OPENAI_KEY',
        'AZURE_OPENAI_DEPLOYMENT',
        'LIVEKIT_URL',
        'LIVEKIT_API_KEY',
        'LIVEKIT_API_SECRET'
    ]
    
    missing_vars = [var for var in required_vars if not os.getenv(var)]
    if missing_vars:
        raise ValueError(f"Missing required environment variables: {', '.join(missing_vars)}")

# Initialize configuration and logging
load_config()
logger = setup_logging(os.getenv('LOG_LEVEL', 'INFO'))

class DynamicLanguageAgent:
    """Agent with real-time language detection and switching"""
    
    def __init__(self):
        self.current_language = 'hi-IN'  # Start with Hinglish
        self.language_scores = {lang: 0 for lang in LANGUAGE_CONFIG.keys()}
        self.last_detected_language = 'hi-IN'
        self.conversation_history = []
        # Will be set from entrypoint after session is created
        self.session: Optional[AgentSession] = None
        # Keep direct model refs for live updates
        self.stt_model: Optional[azure.STT] = None
        self.tts_model: Optional[azure.TTS] = None
        # Timing tracker for performance monitoring
        self.timing_tracker: Optional[ResponseTimingTracker] = None

    @staticmethod
    def _detect_by_script(text: str) -> Optional[str]:
        """Detect language using Unicode script ranges."""
        for ch in text:
            cp = ord(ch)
            if 0x0980 <= cp <= 0x09FF:
                return 'bn-IN'  # Bengali
            if 0x0A00 <= cp <= 0x0A7F:
                return 'pa-IN'  # Punjabi (Gurmukhi)
            if 0x0900 <= cp <= 0x097F:
                return 'hi-IN'  # Hindi (Devanagari)
            if 0x0B80 <= cp <= 0x0BFF:
                return 'ta-IN'  # Tamil
            if 0x0C00 <= cp <= 0x0C7F:
                return 'te-IN'  # Telugu
        if any('a' <= c.lower() <= 'z' for c in text):
            return 'en-IN'
        return None

    def _update_session_language(self, target_language: str) -> bool:
        """Update STT language and TTS voice on the active session.

        Returns True if successfully updated, False otherwise.
        """
        try:
            start_time = time.time()
            
            if not self.session:
                logger.warning("No active session set on agent; cannot switch STT/TTS")
                return False

            if target_language not in LANGUAGE_CONFIG:
                logger.warning(f"Unsupported target language: {target_language}")
                return False

            cfg = LANGUAGE_CONFIG[target_language]
            # Update in-place so the running streams reconnect gracefully
            if self.stt_model:
                self.stt_model.update_options(language=[target_language])
            if self.tts_model:
                self.tts_model.update_options(voice=cfg['azure_voice'], language=target_language)
            
            update_time = (time.time() - start_time) * 1000
            logger.info(f"Session STT/TTS updated -> language={target_language}, voice={cfg['azure_voice']} [{update_time:.1f}ms]")
            return True
        except Exception as e:
            logger.error(f"Failed to update session language to {target_language}: {e}", exc_info=True)
            return False
        
    def detect_language_from_text(self, text: str) -> str:
        """Detect language from text using script + keyword matching"""
        start_time = time.time()
        text_lower = text.lower()
        
        # Prefer script-based detection when possible
        script_lang = self._detect_by_script(text)
        if script_lang:
            detection_time = (time.time() - start_time) * 1000
            logger.info(f"Language detected by script: {script_lang} from text: '{text[:50]}...' [{detection_time:.1f}ms]")
            return script_lang
        
        # Reset scores
        scores = {lang: 0 for lang in LANGUAGE_CONFIG.keys()}
        
        # Check for language-specific keywords
        for lang, config in LANGUAGE_CONFIG.items():
            for keyword in config['detect_keywords']:
                if keyword.lower() in text_lower:
                    scores[lang] += 1
        
        # If clear winner, return it
        max_score = max(scores.values())
        if max_score > 0:
            # Check priority for ties
            for lang in LANGUAGE_PRIORITY:
                if scores[lang] == max_score:
                    detection_time = (time.time() - start_time) * 1000
                    logger.info(f"Language detected: {lang} from text: '{text[:50]}...' [{detection_time:.1f}ms]")
                    return lang
        
        # Default to current language
        detection_time = (time.time() - start_time) * 1000
        logger.debug(f"Language defaulted to current: {self.current_language} [{detection_time:.1f}ms]")
        return self.current_language
    
    @function_tool
    async def switch_language(self, target_language: str) -> Dict[str, str]:
        """Switch to a different language mid-conversation"""
        if target_language in LANGUAGE_CONFIG:
            self.current_language = target_language
            updated = self._update_session_language(target_language)
            logger.info(
                f"Language switched to: {LANGUAGE_CONFIG[target_language]['name']} (session_updated={updated})"
            )
            return {
                "status": "success" if updated else "partial",
                "message": (
                    f"Switched to {LANGUAGE_CONFIG[target_language]['name']}"
                    + (" (audio updated)" if updated else " (audio not updated)")
                ),
                "greeting": LANGUAGE_CONFIG[target_language]['greeting']
            }
        return {"status": "error", "message": "Language not supported"}
    
    @function_tool
    async def detect_and_respond(self, user_text: str) -> Dict[str, str]:
        """Detect language from user input and prepare appropriate response"""
        # Track just the language detection micro-event here (end-to-end is handled via session hooks)
        if self.timing_tracker:
            self.timing_tracker.start_event("language_detection", {
                "input_length": len(user_text),
                "current_language": self.current_language
            })
        
        detected_lang = self.detect_language_from_text(user_text)
        
        if self.timing_tracker:
            self.timing_tracker.end_event("language_detection", {
                "detected": detected_lang,
                "changed": detected_lang != self.current_language
            })
        
        if detected_lang != self.current_language:
            # Time language switch
            if self.timing_tracker:
                self.timing_tracker.start_event("language_switch", {
                    "from": self.current_language,
                    "to": detected_lang
                })
            
            logger.info(f"Language switch detected: {self.current_language} -> {detected_lang}")
            self.current_language = detected_lang
            # Proactively update session audio settings
            updated = self._update_session_language(detected_lang)
            
            if self.timing_tracker:
                self.timing_tracker.end_event("language_switch", {
                    "success": updated,
                    "new_voice": LANGUAGE_CONFIG[detected_lang]['azure_voice']
                })
            
            result = {
                "detected_language": detected_lang,
                "language_name": LANGUAGE_CONFIG[detected_lang]['name'],
                "should_switch": True,
                "audio_updated": bool(updated),
                "response_style": f"Respond in {LANGUAGE_CONFIG[detected_lang]['name']}"
            }
        else:
            result = {
                "detected_language": self.current_language,
                "language_name": LANGUAGE_CONFIG[self.current_language]['name'],
                "should_switch": False,
                "response_style": f"Continue in {LANGUAGE_CONFIG[self.current_language]['name']}"
            }
        
        return result

agent_instance = DynamicLanguageAgent()

async def entrypoint(ctx: JobContext):
    """Multi-language entry point with dynamic switching"""
    try:
        logger.info(f"Starting dynamic language agent for room: {ctx.room.name}")
        # Respect room routing: skip Myntra-prefixed rooms so the Myntra supervisor can own them
        try:
            rn = (ctx.room.name or "").lower()
            if rn.startswith("easebuzz-"):
                logger.info("Room is reserved for Myntra supervisor; skipping in dynamic agent")
                return
        except Exception:
            pass
        
        # Initialize timing tracker for this session (with room reference for client updates)
        session_id = f"{ctx.room.name}_{ctx.job.id[:8] if ctx.job.id else 'unknown'}"
        agent_instance.timing_tracker = ResponseTimingTracker(session_id, room=ctx.room)
        logger.info(f"[TIMING] Initialized timing tracker for session: {session_id}")
        
        # Connect to room
        connect_start = time.time()
        await asyncio.wait_for(ctx.connect(), timeout=30.0)
        connect_time = (time.time() - connect_start) * 1000
        logger.info(f"Connected to room: {ctx.room.name} [{connect_time:.1f}ms]")
        
        company_name = os.getenv('COMPANY_NAME', 'Acme Corp')
        
        # Create agent with multi-language capabilities
        agent = Agent(
            instructions=f"""You are a multilingual AI assistant for {company_name} who can dynamically switch between languages.

LANGUAGE CAPABILITIES:
• Hindi/Hinglish - Mix naturally: "Aapka order check karte hain"
• Punjabi - "Sat Sri Akal ji, kivein madad kar sakda han?"
• English - Professional English when needed
• Tamil - "Vanakkam, eppadi udhavi seiya mudiyum?"
• Telugu - "Namaste, ela sahayam cheyagalanu?"
• Bengali - "Namaskar, kivabe sahajyo korte pari?"

DYNAMIC LANGUAGE SWITCHING:
• Listen carefully to the customer's language
• If they switch languages, immediately adapt
• Common switches:
  - "Main Punjabi vich gall karna chahunda han" → Switch to Punjabi
  - "Can we speak in English?" → Switch to English
  - "Tamil la pesalama?" → Switch to Tamil
  - "Bangla te kotha bolbo?" → Switch to Bengali

RESPONSE RULES:
• Always match the customer's language
• If customer mixes languages, mix similarly
• If unsure, ask: "Aap kis language mein baat karna chahenge? Which language would you prefer?"
• Use natural code-switching for Hinglish

CURRENT STATUS:
• Company: {company_name}
• Starting language: Hinglish (Hindi + English mix)
• Ready to switch to: Punjabi, English, Tamil, Telugu, Bengali

TOOL USE POLICY (MANDATORY):
• On EVERY user message: first call detect_and_respond(user_text)
• If it returns should_switch=True, immediately call switch_language(target_language) BEFORE replying
• After switching, continue the conversation in the detected language

IMPORTANT: When customer speaks in a different language, acknowledge the switch naturally:
- For Punjabi: "Ji haan, Punjabi vich gall kariye"
- For English: "Sure, let's continue in English"
- For Tamil: "Sari, Tamil la pesalam"
""",
            
            tools=[agent_instance.detect_and_respond, agent_instance.switch_language]
        )
        
        # Start with auto-detect across supported languages, bias to Hindi first
        initial_language = 'hi-IN'
        lang_config = LANGUAGE_CONFIG[initial_language]
        logger.info(f"Configuring session with language auto-detect; initial bias: {initial_language}")

        # Build models so we can update them in-place later
        # Azure STT auto-detect supports up to 4 languages in DetectAudioAtStart mode
        detect_langs_env = os.getenv('AUTODETECT_LANGS', 'hi-IN,pa-IN,bn-IN,en-IN')
        detect_langs = [l.strip() for l in detect_langs_env.split(',') if l.strip()]
        if len(detect_langs) > 4:
            logger.warning(f"AUTODETECT_LANGS has {len(detect_langs)} entries; Azure supports max 4. Clipping to first 4.")
            detect_langs = detect_langs[:4]
        logger.info(f"Azure STT auto-detect candidates: {detect_langs}")

        stt_model = azure.STT(
            speech_key=os.getenv("AZURE_SPEECH_KEY"),
            speech_region=os.getenv("AZURE_SPEECH_REGION"),
            language=detect_langs
        )
        tts_model = azure.TTS(
            speech_key=os.getenv("AZURE_SPEECH_KEY"),
            speech_region=os.getenv("AZURE_SPEECH_REGION"),
            voice=lang_config['azure_voice']
        )

        # Store references on agent instance
        agent_instance.stt_model = stt_model
        agent_instance.tts_model = tts_model

        # Configure session
        session_config_start = time.time()
        session = AgentSession(
            vad=silero.VAD.load(),
            stt=stt_model,
            # LLM
            llm=openai.LLM.with_azure(
                azure_deployment=os.getenv('AZURE_OPENAI_DEPLOYMENT'),
                azure_endpoint=os.getenv('AZURE_OPENAI_ENDPOINT'),
                api_version=os.getenv('AZURE_OPENAI_API_VERSION', '2024-08-01-preview'),
                api_key=os.getenv("AZURE_OPENAI_KEY"),
            ),
            # TTS with dynamic voice
            tts=tts_model,
            # Timing
            min_endpointing_delay=float(os.getenv('MIN_ENDPOINTING_DELAY', '0.4')),
            max_endpointing_delay=float(os.getenv('MAX_ENDPOINTING_DELAY', '6.0')),
            agent_false_interruption_timeout=float(os.getenv('FALSE_INTERRUPTION_TIMEOUT', '4.0')),
            user_away_timeout=float(os.getenv('USER_AWAY_TIMEOUT', '30.0')),
        )
        session_config_time = (time.time() - session_config_start) * 1000
        logger.info(f"Session configured [{session_config_time:.1f}ms]")
        
        # Attach timing hooks for STT/LLM/TTS to produce component breakdowns
        @session.on("user_stopped_speaking")
        def _on_user_stopped():
            tt = agent_instance.timing_tracker
            if not tt:
                return
            # Begin a new response cycle window
            tt.events.clear()
            tt.response_count += 1
            tt.start_event("full_response", {"cycle": tt.response_count})
            tt.start_event("stt_processing")

        @session.on("user_speech_committed")
        def _on_stt_final(msg: str):
            tt = agent_instance.timing_tracker
            if not tt:
                return
            tt.end_event("stt_processing", {"text_length": len(msg)})
            # Start LLM timing; will end when response is completed
            tt.start_event("llm_generation")

        @session.on("response_completed")
        def _on_response_completed():
            tt = agent_instance.timing_tracker
            if not tt:
                return
            tt.end_event("llm_generation")
            # Begin TTS synthesis; will end on first agent audio
            tt.start_event("tts_synthesis")

        @session.on("agent_started_speaking")
        def _on_agent_audio():
            tt = agent_instance.timing_tracker
            if not tt:
                return
            tt.end_event("tts_synthesis")
            tt.end_event("full_response")
            tt.log_response_summary()

        logger.info("Starting agent session")
        session_start = time.time()
        await session.start(agent=agent, room=ctx.room)
        session_start_time = (time.time() - session_start) * 1000
        logger.info(f"Agent session started [{session_start_time:.1f}ms]")

        # Expose session to the agent instance so it can switch STT/TTS on-the-fly
        agent_instance.session = session
        
        # Initial greeting in Hinglish
        greeting_instructions = f"""Start with a warm Hinglish greeting:

"Namaste! {company_name} mein aapka swagat hai. Main aapka AI assistant hun. Main Hindi, English, Punjabi, Tamil, Telugu, aur Bengali - in sab languages mein baat kar sakti hun. Aap kis language mein comfortable hain?"

Make it natural and warm."""
        
        logger.info("Generating multilingual greeting")
        greeting_start = time.time()
        await session.generate_reply(instructions=greeting_instructions)
        greeting_time = (time.time() - greeting_start) * 1000
        logger.info(f"Dynamic language agent started successfully - Greeting generated [{greeting_time:.1f}ms]")
        
    except Exception as e:
        logger.error(f"Error in agent: {e}", exc_info=True)
        raise

if __name__ == "__main__":
    logger.info("Starting Dynamic Language Call Center Agent") 
    logger.info(f"Supported languages: {', '.join(LANGUAGE_CONFIG.keys())}")
    
    worker_options = WorkerOptions(
        entrypoint_fnc=entrypoint,
    )
    
    try:
        cli.run_app(worker_options)
    except KeyboardInterrupt:
        logger.info("Shutting down")
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)
