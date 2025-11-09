# websocket_bridge.py - Production WebSocket Bridge for LiveKit
import asyncio
import websockets
import json
import logging
import sys
import signal
import time
import os
from pathlib import Path
from typing import Dict, Optional
from datetime import timedelta
from dotenv import load_dotenv

from livekit import rtc, api
from livekit.api import AccessToken, VideoGrants
import numpy as np
import re
import difflib
import sys
import os
# Add parent directory to path to find utils
# Ensure repo root is importable so `utils` can be found when running from connections/websocket
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from utils.vad_timing import VADTimingTracker

# Production logging setup
def setup_logging() -> logging.Logger:
    """Setup production logging for WebSocket bridge"""
    log_level = getattr(logging, os.getenv('LOG_LEVEL', 'INFO').upper())
    
    # Create logs directory
    Path("logs").mkdir(exist_ok=True)
    
    # Configure handlers
    handlers = [logging.StreamHandler(sys.stdout)]
    
    # Try to add file handler, but don't fail if permission denied
    try:
        file_handler = logging.FileHandler('logs/websocket_bridge.log', mode='a')
        handlers.append(file_handler)
    except (PermissionError, IOError) as e:
        print(f"Warning: Could not create log file: {e}. Logging to console only.")
    
    # Configure logging with structured format
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s',
        handlers=handlers
    )
    
    return logging.getLogger(__name__)

# Load configuration
load_dotenv()
logger = setup_logging()

class LiveKitWebSocketBridge:
    """Production-ready WebSocket bridge for LiveKit integration"""
    
    def __init__(self):
        # Validate required environment variables
        required_vars = ['LIVEKIT_URL', 'LIVEKIT_API_KEY', 'LIVEKIT_API_SECRET']
        missing_vars = [var for var in required_vars if not os.getenv(var)]
        if missing_vars:
            raise ValueError(f"Missing required environment variables: {', '.join(missing_vars)}")
            
        self.livekit_url = os.getenv("LIVEKIT_URL", "ws://localhost:7880")
        self.livekit_api_key = os.getenv("LIVEKIT_API_KEY")
        self.livekit_api_secret = os.getenv("LIVEKIT_API_SECRET")
        self.connections: Dict[str, 'BridgeConnection'] = {}
        self.max_connections = int(os.getenv('MAX_CONNECTIONS', '100'))
        self.connection_timeout = int(os.getenv('CONNECTION_TIMEOUT', '1800'))  # 30 minutes default for support chats
        
        logger.info(f"WebSocket bridge initialized with LiveKit URL: {self.livekit_url}")
        logger.info(f"Configuration: Max connections={self.max_connections}, Timeout={self.connection_timeout}s")
        
    async def start_server(self, host: str = "0.0.0.0", port: int = 8765):
        """Start the production WebSocket bridge server"""
        try:
            logger.info(f"Starting WebSocket bridge server on {host}:{port}")
            
            # Create server with production settings
            server = await websockets.serve(
                self.handle_websocket_connection,
                host,
                port,
                max_size=2**20,  # 1MB max message size
                max_queue=32,    # Connection queue size
                compression=None,  # Disable compression for real-time audio
                ping_interval=30,  # Ping every 30 seconds
                ping_timeout=10,   # Ping timeout
                close_timeout=10   # Close timeout
            )
            
            logger.info("WebSocket bridge server started successfully")
            
            # Setup graceful shutdown
            def signal_handler(signum, frame):
                logger.info(f"Received signal {signum}, shutting down gracefully...")
                server.close()
            
            signal.signal(signal.SIGTERM, signal_handler)
            signal.signal(signal.SIGINT, signal_handler)
            
            # Run server until stopped
            await server.wait_closed()
            
        except Exception as e:
            logger.error(f"Failed to start WebSocket bridge server: {e}")
            raise
    
    async def handle_websocket_connection(self, websocket):
        """Handle new WebSocket connections with rate limiting and validation"""
        # Generate connection ID
        connection_id = f"conn_{int(time.time())}_{id(websocket) % 10000}"
        client_ip = websocket.remote_address[0] if websocket.remote_address else "unknown"
        
        # Check connection limits
        if len(self.connections) >= self.max_connections:
            logger.warning(f"Connection limit reached ({self.max_connections}), rejecting {connection_id} from {client_ip}")
            await websocket.close(code=1013, reason="Server overloaded")
            return
            
        logger.info(f"New WebSocket connection: {connection_id} from {client_ip}")
        
        try:
            # Create bridge connection with timeout
            bridge_conn = BridgeConnection(
                websocket=websocket,
                connection_id=connection_id,
                bridge=self,
                client_ip=client_ip
            )
            
            self.connections[connection_id] = bridge_conn
            
            # Handle connection with timeout
            await asyncio.wait_for(
                bridge_conn.handle_connection(),
                timeout=self.connection_timeout
            )
            
        except asyncio.TimeoutError:
            logger.warning(f"Connection {connection_id} timed out after {self.connection_timeout}s")
        except websockets.exceptions.ConnectionClosed:
            logger.info(f"Connection {connection_id} closed by client")
        except Exception as e:
            logger.error(f"Unexpected error handling connection {connection_id}: {e}", exc_info=True)
        finally:
            # Cleanup connection
            if connection_id in self.connections:
                try:
                    await self.connections[connection_id].cleanup()
                except Exception as cleanup_error:
                    logger.error(f"Error during cleanup for {connection_id}: {cleanup_error}")
                finally:
                    del self.connections[connection_id]
            
            logger.info(f"Connection {connection_id} cleaned up. Active connections: {len(self.connections)}")

class BridgeConnection:
    """Production-ready bridge connection handling LiveKit integration"""
    
    def __init__(self, websocket, connection_id: str, bridge: LiveKitWebSocketBridge, client_ip: str = "unknown"):
        self.websocket = websocket
        self.connection_id = connection_id
        self.bridge = bridge
        self.client_ip = client_ip
        self.room: Optional[rtc.Room] = None
        self.audio_source: Optional[rtc.AudioSource] = None
        self.audio_track: Optional[rtc.LocalAudioTrack] = None
        self._audio_task: Optional[asyncio.Task] = None
        self.created_at = time.time()
        
        # Connection statistics
        self.bytes_sent = 0
        self.bytes_received = 0
        self.messages_sent = 0
        self.messages_received = 0

        # Timing state for client-visible breakdown
        self._timing_cycle_id = 0
        self._user_stop_speaking_time: Optional[float] = None
        self._awaiting_llm_tts: bool = False
        
        # VAD-based timing tracker for accurate latency measurement
        self.vad_tracker = VADTimingTracker(
            session_id=connection_id,
            silence_threshold=300.0,  # Energy threshold for voice detection
            silence_duration=0.3  # 300ms of silence to consider speech ended
        )

        # Track current agent type (for clients that show it) and queue for pre-join controls
        self.current_agent_type: str = "routing"
        self._pending_control_msgs: list[dict] = []
        # Hold the desired initial agent until the agent participant connects (prevents race)
        self._desired_initial_agent: Optional[str] = None

        # Ordered outgoing message queue & sender task to preserve delivery order to UI
        self._send_queue: asyncio.Queue[dict] = asyncio.Queue()
        self._send_task: Optional[asyncio.Task] = None
        # Serialize all websocket sends (JSON + audio) to prevent concurrent send errors
        self._ws_send_lock: asyncio.Lock = asyncio.Lock()
        
    async def handle_connection(self):
        """Handle the lifecycle of a bridge connection"""
        try:
            # Start send loop for ordered message delivery
            if self._send_task is None:
                self._send_task = asyncio.create_task(self._send_loop(), name=f"send_loop_{self.connection_id}")
            async for message in self.websocket:
                await self.process_websocket_message(message)
        except websockets.exceptions.ConnectionClosed as e:
            logger.info(f"WebSocket connection {self.connection_id} closed: {e}")
        except Exception as e:
            logger.error(f"Error in connection {self.connection_id}: {e}")
        finally:
            await self.cleanup()
    
    async def process_websocket_message(self, message):
        """Process incoming WebSocket messages"""
        try:
            logger.debug(f"Received message type: {type(message)}, length: {len(message) if hasattr(message, '__len__') else 'unknown'}")
            
            if isinstance(message, bytes):
                logger.debug(f"Processing binary message of {len(message)} bytes")
                await self.handle_audio_data(message)
            else:
                logger.debug(f"Processing text message: {message[:100]}...")  # Log first 100 chars
                data = json.loads(message)
                await self.handle_control_message(data)
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error for message: {message[:200]}... Error: {e}")
            await self.send_error(f"Invalid JSON message: {str(e)}")
        except Exception as e:
            logger.error(f"Error processing message: {e}")
            await self.send_error(f"Message processing error: {str(e)}")
    
    async def handle_control_message(self, data: dict):
        """Handle control messages (join, leave, etc.)"""
        message_type = data.get("type")

        if message_type == "join_room":
            # Create unique room name with timestamp to ensure fresh agent sessions
            import time
            base_room_name = data.get("room_name", "default-room")
            unique_room_name = f"{base_room_name}-{int(time.time())}-{self.connection_id[-6:]}"
            # Capture initial agent type if provided
            if "agent_type" in data:
                try:
                    self.current_agent_type = str(data.get("agent_type") or "routing")
                    # Defer sending to the room until an agent participant connects
                    self._desired_initial_agent = self.current_agent_type
                except Exception:
                    self.current_agent_type = "routing"
            await self.join_livekit_room(unique_room_name)
            # Do not forward initial agent selection here; wait for agent participant to connect
        elif message_type == "leave_room":
            await self.leave_livekit_room()
        elif message_type == "mute":
            await self.mute_audio(data.get("muted", True))
        elif message_type in ("set_context", "switch_agent", "set_agent", "set_language", 
                               "tts_playback_started", "tts_playback_completed"):
            # Forward control messages to agent via LiveKit data channel
            await self._forward_or_queue(data)
            
            # Log TTS playback events for debugging
            if message_type == "tts_playback_started":
                logger.info("[BRIDGE] Forwarding TTS playback started signal")
            elif message_type == "tts_playback_completed":
                logger.info("[BRIDGE] Forwarding TTS playback completed signal")
        else:
            logger.warning(f"Unknown message type: {message_type}")
    
    async def handle_audio_data(self, audio_data: bytes):
        """Convert WebSocket audio data to LiveKit audio frames"""
        if not self.audio_source:
            return
            
        try:
            # Process audio through VAD tracker for user voice detection
            vad_event = self.vad_tracker.process_user_audio(audio_data)
            
            if vad_event == "speech_ended":
                # User has stopped speaking according to VAD tracker
                self._timing_cycle_id = self.vad_tracker.cycle_count
                logger.info(f"[VAD] User stopped speaking - cycle {self._timing_cycle_id}")
            
            # Assume incoming audio is 16-bit PCM, mono, 48kHz
            # Convert bytes to numpy array
            audio_array = np.frombuffer(audio_data, dtype=np.int16)
            
            # Create AudioFrame
            frame = rtc.AudioFrame(
                data=audio_array.tobytes(),
                sample_rate=48000,
                num_channels=1,
                samples_per_channel=len(audio_array)
            )
            
            # Push to LiveKit
            await self.audio_source.capture_frame(frame)
            
        except Exception as e:
            logger.error(f"Error processing audio data: {e}")
    
    async def join_livekit_room(self, room_name: str):
        """Join a LiveKit room and set up audio tracks"""
        try:
            # Generate access token
            token = self.generate_access_token(room_name, self.connection_id)
            
            # Create room connection
            self.room = rtc.Room()
            self.setup_room_events()
            
            # Connect to room
            await self.room.connect(self.bridge.livekit_url, token)
            logger.info(f"Connected to LiveKit room: {room_name}")
            
            # Store transcription state
            self.last_user_transcription = ""
            self.transcription_accumulator = []
            self.last_send_time = 0
            self.min_send_interval = 1.0  # Minimum 1 second between sends
            # Track the last finalized user transcription we sent to avoid duplicates
            self.last_user_final_sent = ""
            # Cached normalized form to compare with new updates
            self._last_user_transcription_norm = ""
            
            # Register text stream handler for transcriptions
            def handle_transcription_stream(text_reader, participant_identity):
                """Handle incoming transcription text streams
                
                Args:
                    text_reader: The stream object to read text from
                    participant_identity: The identity of the participant sending the stream
                    
                Returns:
                    Coroutine to process the stream
                """
                async def process_stream():
                    try:
                        # Read the entire stream
                        text_parts = []
                        async for chunk in text_reader:
                            if isinstance(chunk, str):
                                text_parts.append(chunk)
                            elif isinstance(chunk, bytes):
                                text_parts.append(chunk.decode('utf-8'))
                        
                        full_text = ''.join(text_parts).strip()
                        
                        if full_text:
                            # Determine speaker based on participant identity
                            speaker = "user" if participant_identity.startswith("conn_") else "agent"
                            
                            if speaker == "user":
                                import time
                                current_time = time.time()
                                
                                # Normalize texts to make comparison resilient to casing/punctuation
                                def _normalize(text: str) -> str:
                                    text = text.lower()
                                    text = re.sub(r"[^a-z0-9\s]", "", text)
                                    text = re.sub(r"\s+", " ", text).strip()
                                    return text

                                new_norm = _normalize(full_text)
                                last_norm = getattr(self, "_last_user_transcription_norm", "")

                                # Heuristic similarity check
                                similarity = difflib.SequenceMatcher(a=last_norm, b=new_norm).ratio() if last_norm else 0.0

                                # Treat as continuation if prefix OR highly similar (accounts for punctuation/casing changes)
                                if (full_text.startswith(self.last_user_transcription) or
                                    last_norm and (new_norm.startswith(last_norm) or similarity >= 0.85)):
                                    # It's a continuation, update our record
                                    self.last_user_transcription = full_text
                                    self._last_user_transcription_norm = new_norm
                                    
                                    # Only send if enough time has passed
                                    if current_time - self.last_send_time >= self.min_send_interval:
                                        logger.info(f"User transcription update: {full_text[:100]}...")
                                        # Send as non-final update so client can update in place
                                        await self.send_message({
                                            "type": "transcription",
                                            "text": full_text,
                                            "speaker": speaker,
                                            "participant_id": participant_identity,
                                            "is_final": False
                                        })
                                        self.last_send_time = current_time
                                    else:
                                        logger.debug(f"Skipping intermediate transcription: {full_text[:50]}...")
                                        
                                # Check if the last transcription is a continuation of this one
                                # (unlikely but handles out-of-order messages)
                                elif self.last_user_transcription.startswith(full_text) or (
                                     last_norm and last_norm.startswith(new_norm)):
                                    # The new one is shorter, ignore it
                                    logger.debug(f"Ignoring shorter transcription: {full_text[:50]}...")
                                    
                                else:
                                    # This is a new transcription segment
                                    # Send the previous one if we haven't already
                                    if self.last_user_transcription and self.last_user_transcription != self.last_user_final_sent:
                                        logger.info(f"New segment detected, sending previous: {self.last_user_transcription[:100]}...")
                                        await self.send_message({
                                            "type": "transcription",
                                            "text": self.last_user_transcription,
                                            "speaker": speaker,
                                            "participant_id": participant_identity,
                                            "is_final": True
                                        })
                                        self.last_user_final_sent = self.last_user_transcription
                                        self.last_send_time = current_time

                                        # Mark when user stops speaking (STT finalization)
                                        self._user_stop_speaking_time = current_time
                                        self._timing_cycle_id += 1
                                        
                                        # Log the user speech end event
                                        logger.info(f"[TIMING] User stopped speaking - cycle {self._timing_cycle_id}")
                                        
                                        # Mark that we're waiting for agent response
                                        self._awaiting_llm_tts = True
                                    
                                    # Start tracking the new segment
                                    self.last_user_transcription = full_text
                                    self._last_user_transcription_norm = new_norm
                                    # Emit initial non-final update for the new segment
                                    await self.send_message({
                                        "type": "transcription",
                                        "text": full_text,
                                        "speaker": speaker,
                                        "participant_id": participant_identity,
                                        "is_final": False
                                    })
                                    
                            else:
                                # Agent transcriptions - send immediately
                                logger.info(f"Agent transcription: {full_text[:100]}...")
                                await self.send_message({
                                    "type": "transcription",
                                    "text": full_text,
                                    "speaker": speaker,
                                    "participant_id": participant_identity,
                                    "is_final": True
                                })
                            
                            # For user transcripts, ensure we always emit a final message
                            # at the end of the text stream for the last segment.
                            if speaker == "user":
                                try:
                                    # If we haven't sent the final for this exact full_text yet, send it now
                                    if full_text and full_text != getattr(self, "last_user_final_sent", ""):
                                        logger.info(f"Finalizing user transcription: {full_text[:100]}...")
                                        await self.send_message({
                                            "type": "transcription",
                                            "text": full_text,
                                            "speaker": speaker,
                                            "participant_id": participant_identity,
                                            "is_final": True
                                        })
                                        self.last_user_final_sent = full_text
                                        self.last_send_time = time.time()
                                        # Mark end-of-speech timing for latency tracking
                                        self._user_stop_speaking_time = self.last_send_time
                                        self._timing_cycle_id += 1
                                        self._awaiting_llm_tts = True
                                except Exception as e:
                                    logger.warning(f"Failed to finalize user transcription: {e}")
                    except Exception as e:
                        logger.error(f"Error handling transcription stream: {e}", exc_info=True)
                
                # Create and return the task
                return asyncio.create_task(process_stream())
            
            # Handler for data messages (including timing)
            @self.room.on("data_received")
            def on_data_received(data_packet: rtc.DataPacket):
                """Handle data messages from agent including timing and control"""
                try:
                    # Decode the data
                    message_str = data_packet.data.decode('utf-8')
                    message = json.loads(message_str)

                    # Forward selected message types to the WebSocket client
                    mtype = message.get('type')
                    if mtype == 'timing':
                        logger.info(
                            f"Received timing data: {message.get('event_name', 'unknown')} - event_type: {message.get('event_type', 'unknown')}"
                        )
                        self.enqueue_message(message)
                    elif mtype in ("agent_switched", "agent_changed", "system", "info", "error", "context_ack", "tool_call", "tool_result"):
                        # Track current agent when notified of a switch
                        try:
                            if mtype == "agent_switched" and message.get("new_agent"):
                                self.current_agent_type = str(message.get("new_agent"))
                            elif mtype == "agent_changed":
                                # Prefer agent_type field over new_agent for consistency
                                agent_type = message.get("agent_type") or message.get("new_agent")
                                if agent_type:
                                    self.current_agent_type = str(agent_type)
                        except Exception:
                            pass
                        self.enqueue_message(message)
                    else:
                        logger.debug(f"Received other data message: {message.get('type', 'unknown')}")
                except Exception as e:
                    logger.error(f"Error processing data message: {e}")
            
            # Register handler for transcription streams
            self.room.register_text_stream_handler("lk.transcription", handle_transcription_stream)
            logger.info("Registered text stream handler for transcriptions and data event handler for timing")
            
            # Create audio source and track for microphone input (48kHz from browser)
            self.audio_source = rtc.AudioSource(sample_rate=48000, num_channels=1)
            self.audio_track = rtc.LocalAudioTrack.create_audio_track("microphone", self.audio_source)
            
            # Publish audio track with microphone source
            await self.room.local_participant.publish_track(
                self.audio_track,
                rtc.TrackPublishOptions(
                    source=rtc.TrackSource.SOURCE_MICROPHONE,
                    red=True, 
                    dtx=True
                )
            )
            
            # Notify WebSocket client
            await self.send_message({
                "type": "room_joined",
                "room_name": room_name,
                "participant_id": self.connection_id,
                "agent_type": self.current_agent_type
            })

            # Flush any queued client control messages
            if self._pending_control_msgs:
                logger.info(f"Flushing {len(self._pending_control_msgs)} pending control messages to room")
                for msg in self._pending_control_msgs:
                    await self._publish_data(msg)
                self._pending_control_msgs.clear()
            
        except Exception as e:
            logger.error(f"Error joining room: {e}")
            await self.send_error(f"Failed to join room: {str(e)}")
    
    def generate_access_token(self, room_name: str, identity: str) -> str:
        """Generate LiveKit access token"""
        grants = VideoGrants(
            room_join=True,
            can_publish=True,
            can_subscribe=True,
            can_publish_data=True,
            room=room_name
        )
        
        token = AccessToken(
            api_key=self.bridge.livekit_api_key,
            api_secret=self.bridge.livekit_api_secret
        ).with_grants(grants).with_identity(identity).with_ttl(timedelta(hours=1))
        
        return token.to_jwt()
    
    def setup_room_events(self):
        """Set up LiveKit room event handlers"""
        @self.room.on("participant_connected")
        def on_participant_connected(participant: rtc.RemoteParticipant):
            logger.info(f"Participant connected: {participant.identity}")
            asyncio.create_task(self.send_message({
                "type": "participant_joined",
                "participant_id": participant.identity
            }))
            # When the agent participant connects, send the desired initial agent and flush queued controls
            try:
                # Heuristic: agent identities begin with 'agent-'
                if participant.identity and str(participant.identity).startswith("agent-"):
                    # DISABLED: Don't send initial agent selection for Myntra agents
                    # The new fixed version starts with routing agent automatically
                    # and uses proper LiveKit handoff pattern
                    
                    # Still flush any other pending control messages if needed
                    if self._pending_control_msgs:
                        logger.info(f"Flushing {len(self._pending_control_msgs)} pending control messages to room")
                        for msg in list(self._pending_control_msgs):
                            # Skip agent_type messages to prevent duplicate agents
                            if msg.get("type") != "agent_type":
                                asyncio.create_task(self._publish_data(msg))
                        self._pending_control_msgs.clear()
            except Exception as e:
                logger.warning(f"Error during initial agent dispatch: {e}")
        
        @self.room.on("track_subscribed")
        def on_track_subscribed(
            track: rtc.Track, 
            publication: rtc.RemoteTrackPublication, 
            participant: rtc.RemoteParticipant
        ):
            if isinstance(track, rtc.AudioTrack):
                logger.info(f"Subscribed to audio track from {participant.identity}")
                self._audio_task = asyncio.create_task(self.handle_incoming_audio_track(track))
    
    async def handle_incoming_audio_track(self, track: rtc.AudioTrack):
        """Convert LiveKit audio to WebSocket messages with proper buffering and rate limiting"""
        audio_stream = rtc.AudioStream(track)
        
        # Add buffering and rate limiting to prevent WebSocket protocol errors
        buffer = []
        last_send_time = time.time()
        min_send_interval = 0.05  # 50ms minimum between sends (20fps max)
        max_buffer_size = 10  # Maximum frames to buffer
        
        logger.info(f"Starting audio forwarding for {self.connection_id} with rate limiting")
        
        async for event in audio_stream:
            try:
                # Extract AudioFrame from AudioFrameEvent
                frame = event.frame
                audio_data = frame.data

                # Process agent audio through VAD tracker
                vad_latency = self.vad_tracker.process_agent_audio(audio_data)
                
                if vad_latency is not None:
                    # VAD detected agent's first voice after user stopped
                    logger.info(f"[VAD-TIMING] End-to-end latency: {vad_latency:.1f}ms (cycle {self.vad_tracker.cycle_count})")
                    
                    # Send timing data to client
                    asyncio.create_task(self.send_message({
                        "type": "timing",
                        "event_type": "summary", 
                        "response_number": self.vad_tracker.cycle_count,
                        "total_time": f"{vad_latency:.1f}",
                        "breakdown": [
                            {
                                "name": "vad_latency",
                                "duration": f"{vad_latency:.1f}",
                                "percentage": "100.0"
                            }
                        ],
                        "metadata": {
                            "cycle": self.vad_tracker.cycle_count,
                            "description": "VAD: Last user word to first agent word",
                            "method": "vad"
                        }
                    }))
                
                # Remove legacy energy-based timing fallback to avoid duplicate detection
                
                # Buffer the audio data
                buffer.append(audio_data)
                current_time = time.time()
                
                # Send buffered data at controlled intervals or when buffer is full
                should_send = (current_time - last_send_time >= min_send_interval or 
                             len(buffer) >= max_buffer_size)
                
                if should_send and buffer and self._is_websocket_ready():
                    try:
                        # Concatenate buffered audio frames
                        combined_audio = b''.join(buffer)
                        buffer.clear()
                        # Serialize send to avoid concurrent writes with JSON sender
                        async with self._ws_send_lock:
                            await self.websocket.send(combined_audio)
                        last_send_time = current_time
                        logger.debug(f"Sent {len(combined_audio)} bytes of audio data")
                        
                    except websockets.exceptions.ConnectionClosed:
                        logger.info(f"WebSocket closed during send for {self.connection_id}")
                        break
                    except Exception as e:
                        logger.error(f"Error sending audio data for {self.connection_id}: {e}")
                        break
                else:
                    if not self._is_websocket_ready():
                        logger.warning(f"WebSocket not ready for {self.connection_id}, stopping audio forwarding")
                        break
                        
            except websockets.exceptions.ConnectionClosed:
                logger.info(f"WebSocket connection closed during audio forwarding for {self.connection_id}")
                break
            except Exception as e:
                logger.error(f"Error processing audio frame for {self.connection_id}: {e}")
                break
                
        logger.info(f"Audio forwarding stopped for {self.connection_id}")
    
    def _is_websocket_ready(self) -> bool:
        """Check if WebSocket is ready for sending data"""
        try:
            import websockets.protocol
            return (self.websocket and 
                    hasattr(self.websocket, 'state') and 
                    self.websocket.state == websockets.protocol.State.OPEN)
        except:
            # Fallback check if websockets.protocol is not available
            return (self.websocket and 
                    hasattr(self.websocket, 'open') and 
                    self.websocket.open)
    
    async def send_message(self, message: dict):
        """Queue JSON message for ordered delivery to WebSocket client."""
        try:
            await self._send_queue.put(message)
        except Exception as e:
            logger.error(f"Error queueing message: {e}")

    def enqueue_message(self, message: dict):
        """Non-async enqueue helper for callbacks."""
        try:
            self._send_queue.put_nowait(message)
        except Exception as e:
            logger.error(f"Error queueing message: {e}")
    
    async def send_error(self, error_message: str):
        """Send error message to WebSocket client"""
        try:
            if self._is_websocket_ready():
                await self.send_message({
                    "type": "error",
                    "message": error_message
                })
        except Exception as e:
            logger.warning(f"Could not send error message: {e}")
    
    async def leave_livekit_room(self):
        """Leave the LiveKit room"""
        if self.room:
            await self.room.disconnect()
            self.room = None
            await self.send_message({"type": "room_left"})
    
    async def mute_audio(self, muted: bool):
        """Mute/unmute audio track"""
        if self.audio_track:
            if muted:
                await self.audio_track.mute()
            else:
                await self.audio_track.unmute()
    
    async def cleanup(self):
        """Clean up resources"""
        logger.info(f"Cleaning up connection {self.connection_id}")
        
        # Stop audio forwarding tasks
        if hasattr(self, '_audio_task') and self._audio_task is not None:
            if not self._audio_task.done():
                self._audio_task.cancel()
                try:
                    await self._audio_task
                except asyncio.CancelledError:
                    pass
            self._audio_task = None
        
        # Unpublish tracks before disconnecting
        if self.room and self.audio_track:
            try:
                await self.room.local_participant.unpublish_track(self.audio_track.sid)
                logger.info(f"Unpublished audio track for {self.connection_id}")
            except Exception as e:
                logger.warning(f"Error unpublishing track: {e}")
        
        # Disconnect from room
        if self.room:
            try:
                await self.room.disconnect()
                logger.info(f"Disconnected from LiveKit room for {self.connection_id}")
            except Exception as e:
                logger.warning(f"Error disconnecting from room: {e}")
            finally:
                self.room = None
                
        # Clean up audio resources
        self.audio_source = None
        self.audio_track = None

        # Stop sender task
        if self._send_task is not None:
            self._send_task.cancel()
            try:
                await self._send_task
            except asyncio.CancelledError:
                pass
            finally:
                self._send_task = None

    async def _send_loop(self):
        """Serializes outgoing JSON messages to preserve order at the client."""
        try:
            while True:
                message = await self._send_queue.get()
                try:
                    async with self._ws_send_lock:
                        await self.websocket.send(json.dumps(message))
                except websockets.exceptions.ConnectionClosed:
                    break
                except Exception as e:
                    logger.error(f"Error sending message: {e}")
        except asyncio.CancelledError:
            pass

    async def _forward_or_queue(self, payload: dict) -> None:
        """Publish control to room or queue until join completes."""
        if self.room and getattr(self.room, 'is_connected', False):
            await self._publish_data(payload)
        else:
            self._pending_control_msgs.append(payload)

    async def _publish_data(self, payload: dict) -> None:
        try:
            data = json.dumps(payload).encode('utf-8')
            if self.room and self.room.local_participant:
                await self.room.local_participant.publish_data(
                    payload=data,
                    reliable=True  # Use new API parameter instead of DataPacket_Kind
                )
        except Exception as e:
            logger.warning(f"Failed to publish data to room: {e}")

def main():
    """Production entry point for WebSocket bridge"""
    import argparse
    
    parser = argparse.ArgumentParser(description='LiveKit WebSocket Bridge Server')
    parser.add_argument('--host', default='0.0.0.0', 
                       help='Host to bind to (default: 0.0.0.0)')
    parser.add_argument('--port', type=int, default=8765,
                       help='Port to listen on (default: 8765)')
    parser.add_argument('--log-level', default='INFO',
                       choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'],
                       help='Set logging level')
    parser.add_argument('--max-connections', type=int, default=100,
                       help='Maximum concurrent connections')
    
    args = parser.parse_args()
    
    # Override environment variables with command line args
    os.environ['LOG_LEVEL'] = args.log_level
    os.environ['MAX_CONNECTIONS'] = str(args.max_connections)
    
    # Reinitialize logger with new level
    global logger
    logger = setup_logging()
    
    logger.info("Starting LiveKit WebSocket Bridge in production mode")
    logger.info(f"Configuration: Host={args.host}, Port={args.port}, "
               f"Max Connections={args.max_connections}, Log Level={args.log_level}")
    
    try:
        bridge = LiveKitWebSocketBridge()
        asyncio.run(bridge.start_server(args.host, args.port))
    except KeyboardInterrupt:
        logger.info("Shutting down gracefully due to keyboard interrupt")
    except Exception as e:
        logger.error(f"Fatal error starting bridge server: {e}", exc_info=True)
        sys.exit(1)

if __name__ == "__main__":
    main()
