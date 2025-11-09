"""
Myntra Multi-Agent System - Fixed Version with Separate Tool Files
Version 1.2.3 Compatible - Non-conflicting data generation
With Natural Conversation and Order Prefetching
Optimized for Indian Market with Hinglish Support
"""

import os
import json
import logging
import time  # CRITICAL FOR time.time() calls
import asyncio
import re
from typing import Optional, Dict, Tuple, List, Any
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables
# Load environment variables (allow .env to override for predictability in local/dev)
load_dotenv(override=True)
# Runtime settings are read from YAML via core.agent_registry

# =======================
# VOICE CONFIGURATION FOR INDIAN MARKET
# =======================
# Azure Speech supports multiple Indian languages and voices
# For Hinglish (Hindi-English code-mixing), we recommend:
# 1. hi-IN-SwaraNeural: Best for Hinglish, natural code-mixing
# 2. hi-IN-MadhurNeural: Male voice option for Hinglish
# 3. en-IN-NeerjaNeural: English-focused but handles some Hindi
# 4. en-IN-PrabhatNeural: Male English voice with Indian accent

# Select voice based on your customer demographics
VOICE_CONFIG = {
    "primary_language": os.getenv("DEFAULT_LANGUAGE", "hi-IN"),  # Hindi for Hinglish
    "tts_voice": os.getenv("AZURE_VOICE_HI_IN", "hi-IN-ArjunNeural"),  # Female Hinglish
    # Alternative voices:
    # "tts_voice": "hi-IN-MadhurNeural",  # Male Hinglish voice
    # "tts_voice": "en-IN-NeerjaNeural",  # English-focused female
    # "tts_voice": "en-IN-PrabhatNeural",  # English-focused male
    
    # STT Configuration
    "stt_languages": ["hi-IN", "en-IN"],  # For multilingual detection (if supported)
    "enable_profanity_filter": False,  # Better for natural conversation
    
    # Voice Style (for supported voices)
    "voice_style": "empathetic",  # Options: neutral, empathetic, newscast, cheerful
    "speech_rate": "1.0",  # 0.5 to 2.0 (1.0 is normal)
    "pitch": "0%",  # -50% to +50%
}

from livekit import rtc
from livekit.agents import (
    AgentSession, JobContext, WorkerOptions,
    cli,
)
from livekit.plugins import azure, openai, silero
try:
    # Optional dependency; only used if ElevenLabs TTS block is enabled.
    from livekit.plugins import elevenlabs  # type: ignore
except Exception:
    elevenlabs = None  # type: ignore
# OpenAI Realtime input transcription options (pydantic model)
try:
    from openai.types.beta.realtime.session import InputAudioTranscription as OAIInputAudioTranscription  # type: ignore
except Exception:
    OAIInputAudioTranscription = None  # type: ignore

from data.context import CustomerContext
from core.agent_registry import get_registry
from agents.shared.session import register_session, touch_session, get_stale_sessions, unregister_session

# Import backchannel handler for Indian conversational patterns
from backchannel_handler import (
    BackchannelHandler, 
    normalize_text_for_matching,
    EXPLICIT_YES,
    EXPLICIT_NO,
    AMBIGUOUS_SINGLES
)

# Configure logging
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# =======================
# HELPER FUNCTIONS
# =======================

# Removed in-file helper functions; utilities now live under agents.shared.*

# Env helpers (module-level so both entrypoint and __main__ can use them)
def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return str(val).strip().lower() in {"1", "true", "yes", "y", "on"}

# Agent classes are now defined in per-agent modules under agents/*/agent.py
    

## Agents moved to per-agent modules: 
## - agents/order_tracking/agent.py
## - agents/price_tag/agent.py
## - agents/seal_tag/agent.py
## - agents/human/agent.py

# =======================
# MAIN ENTRY POINT
# =======================
async def entrypoint(ctx: JobContext):
    """Entry point for LiveKit agent with backchannel handling"""
    logger.info(f"Starting Easebuzz agent with backchannel support for room: {ctx.room.name}")
    
    # Orders are prefetched by the RoutingAgent; skip global load
    
    # No global runtime context stored; agents use per-session context only
    
    # Only handle Easebuzz rooms
    # room_name = (ctx.room.name or "").lower()
    # if not room_name.startswith("easebuzz-"):
    #     logger.info(f"Room {ctx.room.name} is not an Easebuzz room, skipping")
    #     return
    
    # Initialize backchannel handler for Indian conversational patterns
    backchannel_handler = BackchannelHandler(room=ctx.room)
    logger.info("Backchannel handler initialized for Indian speech patterns")
    
    # Create initial routing agent with room reference
    # Prefetch recent orders at call start so they are available in prompts
    # Note: Connection is handled by session.start() when room is provided
    initial_context = CustomerContext(room=ctx.room)
    # Set session key for per-session tool state isolation
    try:
        if ctx.room and getattr(ctx.room, 'name', None):
            initial_context.session_key = ctx.room.name
    except Exception:
        pass
    # Register session for cleanup tracking
    if initial_context.session_key:
        register_session(initial_context.session_key)

    # Initialize MCP Manager if enabled (before creating any agents)
    mcp_enabled = os.getenv("MCP_ENABLED", "true").lower() == "true"
    if mcp_enabled:
        try:
            from mcp import MCPManager, set_mcp_manager
            logger.info("Initializing MCP Manager...")
            mcp_manager = MCPManager()
            await mcp_manager.initialize("myntra/config/mcp.yaml")
            set_mcp_manager(mcp_manager)  # Set global instance
            logger.info(f"MCP Manager initialized with {len(mcp_manager.servers)} servers")
        except Exception as e:
            logger.error(f"Failed to initialize MCP Manager: {e}")
            # Continue without MCP - agents will use fallback tools
    
    # Recent orders are loaded by the RoutingAgent via tool call (prefetch_orders)
    # Create initial routing agent via registry (config-driven)
    registry = get_registry()
    
    # Always use the unified routing agent with MCP support
    routing_agent = registry.create('routing', initial_context)
    logger.info("Created routing agent with MCP support")
    
    # Decide between OpenAI Realtime vs classic STT/LLM/TTS from runtime/env
    def _env_bool(name: str, default: bool = False) -> bool:
        val = os.getenv(name)
        if val is None:
            return default
        return str(val).strip().lower() in {"1", "true", "yes", "y", "on"}

    use_rt_cfg = _env_bool('USE_OPENAI_REALTIME', False)
    rt_api_key = os.getenv('RT_OPENAI_API_KEY') or os.getenv('OPENAI_API_KEY')
    rt_model = os.getenv('RT_OPENAI_REALTIME_MODEL', 'gpt-realtime')
    rt_voice = os.getenv('RT_OPENAI_VOICE', 'alloy')
    # Transcription language for Realtime (fixes auto-switching to Urdu). ISO 639-1 like 'hi', fallback derived from primary_language
    rt_tr_lang = os.getenv('RT_INPUT_TRANSCRIPTION_LANGUAGE')
    if not rt_tr_lang:
        # Derive from primary language like 'hi-IN' -> 'hi'
        prim = VOICE_CONFIG.get('primary_language', 'hi-IN')
        rt_tr_lang = (prim.split('-')[0] or 'hi').lower()

    session_kwargs = dict(
        # VAD configuration - keeps sensitive to short utterances/backchannels
        vad=silero.VAD.load(),
        # CRITICAL: Interruption parameters for backchannel handling
        allow_interruptions=True,
        min_interruption_duration=1.0,
        min_interruption_words=2,
        # Turn detection (kept as VAD; Realtime also has server-side VAD)
        turn_detection="vad",
        # Context
        userdata=initial_context,
    )

    if use_rt_cfg:
        logger.info(f"[INIT] Using OpenAI Realtime: model={rt_model}, voice={rt_voice}, lang={rt_tr_lang}")
        # OpenAI Realtime handles ASR+LLM+TTS end-to-end
        if not rt_api_key:
            logger.error("USE_OPENAI_REALTIME=true but no RT_OPENAI_API_KEY/OPENAI_API_KEY found")
        # Build transcription options with fixed language to avoid auto-switch
        input_tr_opts = None
        try:
            if OAIInputAudioTranscription is not None:
                tr_model = os.getenv('RT_OPENAI_TRANSCRIBE_MODEL', 'gpt-4o-mini-transcribe')
                input_tr_opts = OAIInputAudioTranscription(model=tr_model, language=rt_tr_lang)
        except Exception as e:
            logger.warning(f"Failed to build InputAudioTranscription options, falling back to defaults: {e}")

        if input_tr_opts is not None:
            session_kwargs.update({
                'llm': openai.realtime.RealtimeModel(
                    api_key=rt_api_key,
                    model=rt_model,
                    voice=rt_voice,
                    input_audio_transcription=input_tr_opts
                )
            })
        else:
            # Fallback without explicit language (still works; model default applies)
            session_kwargs.update({
                'llm': openai.realtime.RealtimeModel(
                    api_key=rt_api_key,
                    model=rt_model,
                    voice=rt_voice
                ),
            })
    else:
        logger.info("[INIT] Using classic Azure stack: Azure STT + Azure OpenAI + Azure TTS")
        # Classic path: Azure STT + Azure OpenAI LLM + Azure TTS
        session_kwargs.update({
            'stt': azure.STT(
                speech_key=os.getenv("AZURE_SPEECH_KEY"),
                speech_region=os.getenv("AZURE_SPEECH_REGION"),
                language=VOICE_CONFIG["primary_language"],
            ),
            'llm': openai.LLM.with_azure(
                azure_deployment=os.getenv('AZURE_OPENAI_DEPLOYMENT'),
                azure_endpoint=os.getenv('AZURE_OPENAI_ENDPOINT'),
                api_version=os.getenv('AZURE_OPENAI_API_VERSION', '2024-08-01-preview'),
                api_key=os.getenv('AZURE_OPENAI_KEY'),
            ),
            # 'tts': elevenlabs.TTS(
            #     voice_id="0ZOhGcBopt9S6GBK8tnj",
            #     model="eleven_multilingual_v2",
            #     voice_settings=elevenlabs.VoiceSettings(
            #         stability=0.72,
            #         similarity_boost=0.84,
            #         style=0.22,
            #         speed=0.95,
            #         use_speaker_boost=True,
            #     ),
            # ),
            'tts': azure.TTS(
                speech_key=os.getenv("AZURE_SPEECH_KEY"),
                speech_region=os.getenv("AZURE_SPEECH_REGION"),
                voice=VOICE_CONFIG["tts_voice"],
            ),
        })

    # Create session with selected modality stack
    session = AgentSession(**session_kwargs)
    
    # Attach event handlers for backchannel detection
    
    @session.on('agent_state_changed')
    def on_agent_state_changed(ev):
        """Track agent speaking state"""
        backchannel_handler.on_agent_state_changed(ev.new_state)
        if initial_context.session_key:
            touch_session(initial_context.session_key)
    
    @session.on('conversation_item_added')
    def on_conversation_item_added(ev):  # CRITICAL: Keep synchronous
        """
        Filter backchannels from LLM pipeline
        CRITICAL ORDER: 
        1. Clear STT buffer first (sync)
        2. Then filter ChatContext (async)
        """
        if not hasattr(ev, 'item'):
            return
        
        # PART 1: Detect questions in agent messages
        if ev.item.role == 'assistant':
            # Notify handler for question detection
            backchannel_handler.on_conversation_item_added({
                'role': ev.item.role,
                'content': ev.item.text_content or ''
            })
            # Forward agent text to clients as a transcription message
            try:
                if ctx and ctx.room and getattr(ctx.room, 'local_participant', None):
                    text = ev.item.text_content or ''
                    if text:
                        awaitable = ctx.room.local_participant.publish_data(
                            payload=json.dumps({
                                'type': 'transcription',
                                'text': text,
                                'speaker': 'agent',
                                'participant_id': 'agent',
                                'is_final': True,
                            }).encode('utf-8'),
                            reliable=True,
                        )
                        # The event handler is sync; schedule async publish
                        asyncio.create_task(awaitable)
            except Exception:
                pass
            if initial_context.session_key:
                touch_session(initial_context.session_key)
            return
        
        # PART 2: Filter user backchannels
        if ev.item.role == 'user':
            text_content = ev.item.text_content or ''
            
            # Quick non-mutating check
            # Use _matches_backchannel (it normalizes internally)
            is_ack = backchannel_handler._matches_backchannel(text_content)
            
            # Count words from normalized text (same as classifier)
            normalized = normalize_text_for_matching(text_content)
            word_count = len(normalized.split())
            
            # Determine if we should filter
            should_filter = False
            filter_reason = ""
            
            # Check 1: Agent currently speaking
            if backchannel_handler.state.agent_speaking:
                if is_ack and word_count <= 2:
                    should_filter = True
                    filter_reason = "agent_speaking"
            
            # Check 2: Transition buffer (0-500ms after speech)
            elif (backchannel_handler.state.awaiting_confirmation and 
                  backchannel_handler.state.question_asked_time):
                time_since_question = time.time() - backchannel_handler.state.question_asked_time
                if time_since_question < 0.5 and is_ack and word_count <= 2:
                    should_filter = True
                    filter_reason = "transition_buffer"
            
            # Check 3: No confirmation context
            elif not backchannel_handler.state.awaiting_confirmation:
                if is_ack and word_count <= 2:
                    should_filter = True
                    filter_reason = "no_confirmation_context"
            
            # Apply filtering if needed
            if should_filter:
                # STEP 1: Clear STT buffer IMMEDIATELY (sync)
                try:
                    session.clear_user_turn()
                    logger.info(
                        f"[STT CLEARED] '{text_content}' | "
                        f"Words: {word_count} | "
                        f"Reason: {filter_reason}"
                    )
                except Exception as e:
                    logger.error(f"Failed to clear STT: {e}")
                
                # STEP 2: Schedule ChatContext filtering (async)
                async def filter_chat_context():
                    try:
                        current_agent = session.current_agent
                        if not current_agent or not hasattr(current_agent, 'chat_ctx'):
                            return
                        
                        ctx = current_agent.chat_ctx.copy()
                        if not hasattr(ctx, 'items'):
                            return
                        
                        # Filter by ID
                        original_len = len(ctx.items)
                        ctx.items = [item for item in ctx.items if item.id != ev.item.id]
                        
                        if len(ctx.items) < original_len:
                            await current_agent.update_chat_ctx(ctx)
                            logger.info(f"[CONTEXT FILTERED] Removed backchannel ID: {ev.item.id}")
                    except Exception as e:
                        logger.error(f"ChatContext filter failed: {e}")
                
                # Use asyncio.create_task for async work
                asyncio.create_task(filter_chat_context())
                
                # Final log
                logger.info(f"[BACKCHANNEL FILTERED] Complete: {filter_reason}")
    
    @session.on('user_input_transcribed')
    def on_user_transcript(ev):
        """
        EARLIEST interception point - catches utterances before conversation_item_added
        This is CRITICAL for preventing pre-speech gap confirmations from reaching LLM
        """
        transcript = ev.get('transcript', '').strip() if hasattr(ev, 'get') else getattr(ev, 'transcript', '').strip()
        if not transcript:
            return
        if initial_context.session_key:
            touch_session(initial_context.session_key)
        
        # Normalize for consistent matching
        normalized = transcript.lower().strip()
        normalized = re.sub(r'[^\w\s]', '', normalized)
        words = normalized.split()
        word_count = len(words)
        
        # CRITICAL: Check pre-speech gap
        if backchannel_handler.state.awaiting_confirmation and backchannel_handler.state.question_asked_time is None:
            logger.info(f"[PRE-SPEECH INTERCEPTED] '{transcript}' before question_asked_time set")
            
            # Check if it's an explicit yes/no that needs holding
            if normalized in EXPLICIT_YES or normalized in EXPLICIT_NO:
                # CRITICAL CAUTION FIX: Set pending state HERE before returning
                backchannel_handler.state.pending_confirmation = normalized
                backchannel_handler.state.pending_confidence = 0.9
                backchannel_handler.state.reconfirmation_needed = True
                
                # Set appropriate reconfirmation prompt
                if normalized in EXPLICIT_YES:
                    backchannel_handler.state.reconfirmation_prompt = "Bas confirm karne ke liye - kya aap proceed karna chahte hain?"
                else:
                    backchannel_handler.state.reconfirmation_prompt = "Confirm karne ke liye - kya aap nahi chahte?"
                
                logger.info(f"[PRE-SPEECH] Set pending: '{normalized}' with reconfirmation")
            
            # Clear STT buffer to prevent reaching LLM
            try:
                session.clear_user_turn()  # LiveKit 1.2.3 API for clearing STT
                logger.info(f"[STT CLEARED] Pre-speech gap: '{transcript}'")
            except Exception as e:
                logger.error(f"Failed to clear STT in pre-speech gap: {e}")
            
            return  # Early return prevents further processing
        
        # Additional playback safety check
        if backchannel_handler.state.tts_playing and word_count <= 2:
            logger.info(f"[PLAYBACK INTERCEPTED] '{transcript}' during TTS playback")
            
            # Check if it's an explicit confirmation to hold
            if normalized in EXPLICIT_YES or normalized in EXPLICIT_NO:
                backchannel_handler.state.pending_confirmation = normalized
                backchannel_handler.state.pending_confidence = 0.85
                backchannel_handler.state.reconfirmation_needed = True
                
                if normalized in EXPLICIT_YES:
                    backchannel_handler.state.reconfirmation_prompt = "Aapne abhi kaha 'haan' - kya main proceed karun?"
                else:
                    backchannel_handler.state.reconfirmation_prompt = "Aapne kaha 'nahi' - kya aap cancel karna chahte hain?"
                
                logger.info(f"[PLAYBACK] Set pending: '{normalized}' with reconfirmation")
            
            # Clear STT during playback
            try:
                session.clear_user_turn()
                logger.info(f"[STT CLEARED] During playback: '{transcript}'")
            except Exception as e:
                logger.error(f"Failed to clear STT during playback: {e}")
            
            return
        
        # Regular backchannel classification (for logging only)
        is_final = ev.is_final if hasattr(ev, 'is_final') else True
        if is_final:
            classification = backchannel_handler.classify_transcript(
                transcript,
                True  # is_final
            )
            
            # Log classification for debugging
            if classification['type'] == 'backchannel':
                logger.info(
                    f"[BACKCHANNEL] '{transcript}' - "
                    f"Reason: {classification.get('reason', 'unknown')} - "
                    f"Confidence: {classification.get('confidence', 0):.2f}"
                )
            else:
                logger.debug(
                    f"[RESPONSE] '{transcript}' - "
                    f"Reason: {classification.get('reason', 'unknown')}"
                )

            # Forward user text to clients as a transcription message
            try:
                if ctx and ctx.room and getattr(ctx.room, 'local_participant', None):
                    awaitable = ctx.room.local_participant.publish_data(
                        payload=json.dumps({
                            'type': 'transcription',
                            'text': transcript,
                            'speaker': 'user',
                            'participant_id': 'user',
                            'is_final': True,
                        }).encode('utf-8'),
                        reliable=True,
                    )
                    asyncio.create_task(awaitable)
            except Exception as e:
                logger.debug(f"Failed to forward user transcription: {e}")
    
    # v10.0: Handle TTS events for backchannel state machine
    @session.on('tts_started')
    def on_tts_started(ev):
        """Handle TTS playback start event from LiveKit"""
        tts_id = getattr(ev, 'id', None) or getattr(ev, 'correlation_id', None)
        logger.info(f"[TTS] LiveKit TTS started event, id={tts_id}")
        backchannel_handler.on_tts_playback_started(tts_id)
    
    @session.on('tts_completed')
    def on_tts_completed(ev):
        """Handle TTS playback completion event from LiveKit"""
        tts_id = getattr(ev, 'id', None) or getattr(ev, 'correlation_id', None)
        logger.info(f"[TTS] LiveKit TTS completed event, id={tts_id}")
        backchannel_handler.on_tts_playback_completed(tts_id)
    
    @session.on('tts_interrupted')
    def on_tts_interrupted(ev):
        """Handle TTS interruption event from LiveKit"""
        tts_id = getattr(ev, 'id', None) or getattr(ev, 'correlation_id', None)
        logger.info(f"[TTS] LiveKit TTS interrupted event, id={tts_id}")
        backchannel_handler.on_playback_interrupted(tts_id)
    
    # Optional: Handle false interruptions gracefully
    @session.on('agent_false_interruption')  
    def on_false_interruption(ev):
        """
        Handle false interruptions (user spoke but didn't complete turn)
        This helps with backchannel recovery
        """
        logger.info("[FALSE_INTERRUPTION] Detected, agent will continue")
        # Agent automatically continues, no action needed

    # Forward LiveKit transcription text stream to data channel for all clients (WebRTC & WebSocket)
    try:
        def _handle_transcription_stream(text_reader, participant_identity):
            async def _process_stream():
                try:
                    parts = []
                    async for chunk in text_reader:
                        if isinstance(chunk, str):
                            parts.append(chunk)
                        elif isinstance(chunk, bytes):
                            parts.append(chunk.decode('utf-8', errors='ignore'))
                    full_text = (''.join(parts)).strip()
                    if not full_text:
                        return
                    speaker = 'user' if str(participant_identity or '').startswith('conn_') else 'agent'
                    try:
                        await ctx.room.local_participant.publish_data(
                            payload=json.dumps({
                                'type': 'transcription',
                                'text': full_text,
                                'speaker': speaker,
                                'participant_id': str(participant_identity or ''),
                                'is_final': True,
                            }).encode('utf-8'),
                            reliable=True,
                        )
                    except Exception as e:
                        logger.warning(f"Failed to forward transcription via data channel: {e}")
                except Exception as e:
                    logger.error(f"Transcription stream error: {e}")
            return asyncio.create_task(_process_stream())

        ctx.room.register_text_stream_handler('lk.transcription', _handle_transcription_stream)
        logger.info("Registered text stream handler in agent for data-channel transcripts")
    except Exception as e:
        logger.warning(f"Could not register transcription handler on room: {e}")

    # Log metrics periodically for tuning
    async def log_metrics():
        """Log backchannel metrics every minute for tuning"""
        while True:
            await asyncio.sleep(60)  # Every minute
            metrics = backchannel_handler.get_metrics()
            logger.info(f"[METRICS] Backchannels: {metrics['backchannel_count']}, "
                       f"Responses: {metrics['response_count']}, "
                       f"Total: {metrics['total_processed']}")
    
    # Start metrics logging
    asyncio.create_task(log_metrics())
    
    # Create async lock for single-flight switching
    switch_lock = asyncio.Lock()
    
    # Handler for client control messages
    @ctx.room.on("data_received")
    def on_data_received(data_packet: rtc.DataPacket):
        """Handle control messages from client UI"""
        
        # Create async task to handle the data
        async def handle_data():
            try:
                message = json.loads(data_packet.data.decode('utf-8'))
                msg_type = message.get('type')
                if initial_context.session_key:
                    touch_session(initial_context.session_key)
                
                if msg_type == 'switch_agent':
                    async with switch_lock:  # Prevent concurrent switches
                        requested_agent = message.get('agent_type', '')
                        # Look up via registry (UI label -> internal id)
                        spec = registry.get_by_ui(requested_agent)
                        if not spec:
                            logger.warning(f"Invalid agent type requested: {requested_agent}")
                            return
                        internal_type = spec.id
                        logger.info(f"Processing switch to {internal_type} agent (via registry)")
                        
                        # Interrupt current speech if any using session-level interrupt
                        try:
                            await session.interrupt()
                            logger.info("Interrupted current speech for agent switch")
                        except Exception as e:
                            logger.warning(f"Failed to interrupt speech: {e}")
                        
                        # Get or create customer context
                        customer_context = session.userdata if session.userdata else initial_context
                        customer_context.current_agent = internal_type
                        customer_context.current_agent_name = f"{internal_type.replace('_', ' ').title()} Specialist"
                        customer_context.needs_introduction = True
                        
                        # Create new agent instance via registry
                        new_agent = registry.create(internal_type, customer_context, chat_ctx=session.chat_ctx)
                        
                        # Update session with new agent
                        session.update_agent(new_agent)
                        
                        # The agent's on_enter method will send the UI notification
                        # once the handoff is complete, preventing race conditions
                        logger.info(f"Initiated switch to {internal_type} agent")
                        
                elif msg_type == 'tts_playback_started':
                    logger.info("[PLAYBACK] TTS started (client signal)")
                    backchannel_handler.state.tts_playing = True
                    
                elif msg_type == 'tts_playback_completed':
                    logger.info("[PLAYBACK] TTS completed (client signal)")
                    backchannel_handler.state.tts_playing = False
                    
                    # NOW it's truly safe to accept confirmations
                    if backchannel_handler.state.awaiting_confirmation:
                        backchannel_handler.state.question_asked_time = time.time()
                        logger.info("[PLAYBACK] Confirmation window activated via client signal")
                        
                        # CRITICAL: Check for held confirmation and inject reconfirmation
                        if backchannel_handler.state.pending_confirmation:
                            logger.info(
                                f"[PLAYBACK] Rechecking held: '{backchannel_handler.state.pending_confirmation}'"
                            )
                            backchannel_handler._check_pending_confirmation()
                            
                            # Get the reconfirmation prompt and inject it
                            reconfirm_prompt = backchannel_handler.get_reconfirmation_prompt()
                            if reconfirm_prompt:
                                logger.info(f"[RECONFIRM] Injecting after playback: {reconfirm_prompt}")
                                # CAUTION FIX: Use simpler API without nested session reference
                                await session.generate_reply(instructions=reconfirm_prompt)
                    
                elif msg_type == 'set_context':
                    # Sanitize and validate context data
                    order_id = str(message.get('order_id', '')).strip()[:20]  # Limit length
                    issue_type = str(message.get('issue_type', '')).strip().lower()
                    
                    # Update context
                    customer_context = session.userdata if session.userdata else initial_context
                    if order_id:
                        customer_context.add_order_id(order_id)
                    if issue_type and issue_type in ['order_tracking', 'price_tag', 'seal_tag', 'escalation']:
                        customer_context.issue_type = issue_type
                    
                    # v10.0: Track explicit request for anti-bounce bypass
                    if 'explicit_request' in message:
                        customer_context.explicit_request = str(message.get('explicit_request', ''))
                    
                    # Send acknowledgment
                    await ctx.room.local_participant.publish_data(
                        payload=json.dumps({
                            "type": "context_ack",
                            "order_id": order_id,
                            "issue_type": customer_context.issue_type,
                            "order_ids": customer_context.order_ids
                        }).encode('utf-8'),
                        reliable=True
                    )
                    logger.info(f"Context updated: order_id={order_id}, issue_type={issue_type}")
                    
            except json.JSONDecodeError:
                logger.warning("Received invalid JSON data")
            except Exception as e:
                logger.error(f"Error handling data message: {e}")
        
        # Execute the async handler
        asyncio.create_task(handle_data())

    # Attempt to cleanup on room disconnect (best-effort; event name may vary)
    try:
        @ctx.room.on("disconnected")
        def on_room_disconnected(_: rtc.DisconnectReason = None):
            try:
                if initial_context.session_key:
                    from agents.order_tracking.tools import clear_session_state as clear_ot
                    from agents.price_tag.tools import clear_session_state as clear_pt
                    from agents.seal_tag.tools import clear_session_state as clear_st
                    clear_ot(initial_context.session_key)
                    clear_pt(initial_context.session_key)
                    clear_st(initial_context.session_key)
                    unregister_session(initial_context.session_key)
                    logger.info(f"[CLEANUP] Room disconnected; cleared session state: {initial_context.session_key}")
            except Exception as e:
                logger.warning(f"Failed to cleanup on room disconnect: {e}")
    except Exception:
        # If the event is not supported, periodic cleanup still handles it
        pass

    # Additional cleanup trigger when the remote participant leaves
    try:
        @ctx.room.on("participant_disconnected")
        def on_participant_disconnected(_: rtc.RemoteParticipant):
            try:
                # If no remote participants remain, cleanup session state
                remaining = getattr(ctx.room, 'remote_participants', None)
                if remaining is not None and len(list(remaining.values() if isinstance(remaining, dict) else remaining)) == 0:
                    if initial_context.session_key:
                        from agents.order_tracking.tools import clear_session_state as clear_ot
                        from agents.price_tag.tools import clear_session_state as clear_pt
                        from agents.seal_tag.tools import clear_session_state as clear_st
                        clear_ot(initial_context.session_key)
                        clear_pt(initial_context.session_key)
                        clear_st(initial_context.session_key)
                        unregister_session(initial_context.session_key)
                        logger.info(f"[CLEANUP] All participants left; cleared session state: {initial_context.session_key}")
            except Exception as e:
                logger.warning(f"Failed to cleanup on participant disconnect: {e}")
    except Exception:
        pass
    
    # Ensure tools are initialized before starting session
    # The agent initializes tools async in constructor, but we need to wait
    if hasattr(routing_agent, 'initialize_tools'):
        try:
            await routing_agent.initialize_tools()
        except Exception as e:
            logger.warning(f"Tool initialization warning: {e}")
    
    # Start session
    await session.start(agent=routing_agent, room=ctx.room)
    
    # Generate initial greeting with warmth
    await session.generate_reply(
        instructions="Hello! Welcome to Easebuzz support. I'm here to help with your orders and any concerns you might have. How can I assist you today?"
    )

# CLI runner
if __name__ == "__main__":
    # Orders are prefetched by the RoutingAgent; skip global load
    
    # Log backchannel support
    logger.info("Starting Easebuzz agent with Indian backchannel support enabled")
    logger.info("Backchannel patterns include: ha, acha, theek hai, ji, okay, hmm, etc.")
    
    # Ensure required environment variables
    use_rt = _env_bool('USE_OPENAI_REALTIME', False)

    common_required = ['LIVEKIT_URL', 'LIVEKIT_API_KEY', 'LIVEKIT_API_SECRET']
    rt_required = ['RT_OPENAI_API_KEY'] if use_rt else []
    azure_required = [] if use_rt else [
        'AZURE_SPEECH_KEY', 'AZURE_SPEECH_REGION',
        'AZURE_OPENAI_ENDPOINT', 'AZURE_OPENAI_KEY', 'AZURE_OPENAI_DEPLOYMENT'
    ]

    required_vars = common_required + rt_required + azure_required
    missing_vars = [var for var in required_vars if not os.getenv(var)]
    if missing_vars:
        logger.error(f"Missing required environment variables: {missing_vars}")
        logger.error("Please check your .env file")
        exit(1)
    
    # Run the agent
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
        )
    )

    # Background cleanup task for inactive sessions
    async def cleanup_inactive_sessions():
        while True:
            try:
                from core.agent_registry import get_registry
                cleanup_interval = int(get_registry().get_runtime_value('cleanup_interval_sec', 60) or 60)
                session_idle = int(get_registry().get_runtime_value('session_idle_timeout_sec', 900) or 900)
                await asyncio.sleep(cleanup_interval)
                stale = get_stale_sessions(session_idle)
                if not stale:
                    continue
                from agents.order_tracking.tools import clear_session_state as clear_ot
                from agents.price_tag.tools import clear_session_state as clear_pt
                from agents.seal_tag.tools import clear_session_state as clear_st
                for key in stale:
                    try:
                        clear_ot(key)
                    except Exception:
                        pass
                    try:
                        clear_pt(key)
                    except Exception:
                        pass
                    try:
                        clear_st(key)
                    except Exception:
                        pass
                    unregister_session(key)
                    logger.info(f"[CLEANUP] Cleared session state for idle session: {key}")
            except Exception as e:
                logger.warning(f"Cleanup task error: {e}")

    asyncio.create_task(cleanup_inactive_sessions())
