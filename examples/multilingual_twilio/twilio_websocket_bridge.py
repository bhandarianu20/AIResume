#!/usr/bin/env python3
"""
Twilio to WebSocket Bridge for Call Center AI
This bridges Twilio Voice calls to your existing WebSocket/LiveKit infrastructure
"""

import asyncio
import websockets
import json
import logging
import sys
import os
import time
import base64
import struct
import numpy as np
from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime
from aiohttp import web
from scipy import signal
from fractions import Fraction
from concurrent.futures import ThreadPoolExecutor

# Add parent directory to path for imports
sys.path.append(str(Path(__file__).parent.parent))

# Setup logging
def setup_logging() -> logging.Logger:
    """Setup logging for Twilio bridge"""
    log_level = logging.INFO
    
    # Create logs directory
    Path("logs").mkdir(exist_ok=True)
    
    # Configure logging
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s',
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler('logs/twilio_bridge.log', mode='a')
        ]
    )
    
    return logging.getLogger(__name__)

logger = setup_logging()

# Audio conversion utilities
def ulaw_decode(ulaw_bytes: bytes) -> np.ndarray:
    """Decode μ-law audio to 16-bit PCM"""
    # μ-law decoding table
    ULAW_TABLE = [
        -32124, -31100, -30076, -29052, -28028, -27004, -25980, -24956,
        -23932, -22908, -21884, -20860, -19836, -18812, -17788, -16764,
        -15996, -15484, -14972, -14460, -13948, -13436, -12924, -12412,
        -11900, -11388, -10876, -10364, -9852, -9340, -8828, -8316,
        -7932, -7676, -7420, -7164, -6908, -6652, -6396, -6140,
        -5884, -5628, -5372, -5116, -4860, -4604, -4348, -4092,
        -3900, -3772, -3644, -3516, -3388, -3260, -3132, -3004,
        -2876, -2748, -2620, -2492, -2364, -2236, -2108, -1980,
        -1884, -1820, -1756, -1692, -1628, -1564, -1500, -1436,
        -1372, -1308, -1244, -1180, -1116, -1052, -988, -924,
        -876, -844, -812, -780, -748, -716, -684, -652,
        -620, -588, -556, -524, -492, -460, -428, -396,
        -372, -356, -340, -324, -308, -292, -276, -260,
        -244, -228, -212, -196, -180, -164, -148, -132,
        -120, -112, -104, -96, -88, -80, -72, -64,
        -56, -48, -40, -32, -24, -16, -8, 0,
        32124, 31100, 30076, 29052, 28028, 27004, 25980, 24956,
        23932, 22908, 21884, 20860, 19836, 18812, 17788, 16764,
        15996, 15484, 14972, 14460, 13948, 13436, 12924, 12412,
        11900, 11388, 10876, 10364, 9852, 9340, 8828, 8316,
        7932, 7676, 7420, 7164, 6908, 6652, 6396, 6140,
        5884, 5628, 5372, 5116, 4860, 4604, 4348, 4092,
        3900, 3772, 3644, 3516, 3388, 3260, 3132, 3004,
        2876, 2748, 2620, 2492, 2364, 2236, 2108, 1980,
        1884, 1820, 1756, 1692, 1628, 1564, 1500, 1436,
        1372, 1308, 1244, 1180, 1116, 1052, 988, 924,
        876, 844, 812, 780, 748, 716, 684, 652,
        620, 588, 556, 524, 492, 460, 428, 396,
        372, 356, 340, 324, 308, 292, 276, 260,
        244, 228, 212, 196, 180, 164, 148, 132,
        120, 112, 104, 96, 88, 80, 72, 64,
        56, 48, 40, 32, 24, 16, 8, 0
    ]
    
    # Convert bytes to numpy array of 16-bit PCM values
    pcm_values = np.array([ULAW_TABLE[b] for b in ulaw_bytes], dtype=np.int16)
    return pcm_values

def ulaw_encode(pcm_array: np.ndarray) -> bytes:
    """Encode 16-bit PCM to μ-law"""
    # Ensure input is int16
    if pcm_array.dtype != np.int16:
        pcm_array = pcm_array.astype(np.int16)
    
    # μ-law encoding
    ULAW_BIAS = 132
    MAX_ULAW = 8158
    
    result = []
    for sample in pcm_array:
        # Get the sign
        sign = 0 if sample >= 0 else 0x80
        if sign:
            sample = -sample
        
        # Clip the value
        sample = min(sample, MAX_ULAW)
        
        # Add bias
        sample = sample + ULAW_BIAS
        
        # Find the position
        position = 7
        mask = 0x4000
        while position > 0 and not (sample & mask):
            position -= 1
            mask >>= 1
        
        # Build the byte
        if position > 0:
            lsb = (sample >> (position + 2)) & 0x0F
        else:
            lsb = (sample >> 3) & 0x0F
        
        ulaw_byte = ~(sign | (position << 4) | lsb) & 0xFF
        result.append(ulaw_byte)
    
    return bytes(result)

def resample_audio(audio_data: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Resample audio using high-quality polyphase filtering (scipy.signal.resample_poly)."""
    if orig_sr == target_sr or audio_data.size == 0:
        return audio_data.astype(np.int16, copy=False)

    # Compute rational ratio target/orig with small integers
    ratio = Fraction(target_sr, orig_sr).limit_denominator()
    up, down = ratio.numerator, ratio.denominator

    # Convert to float for processing, then clip and cast back to int16
    resampled = signal.resample_poly(audio_data.astype(np.float32), up, down)
    return np.clip(resampled, -32768, 32767).astype(np.int16)

class TwilioWebSocketBridge:
    """Bridges Twilio Voice calls to WebSocket/LiveKit infrastructure"""
    
    def __init__(self, websocket_url: str = "ws://localhost:8765"):
        self.websocket_url = websocket_url
        self.active_calls: Dict[str, 'TwilioCallSession'] = {}
        self.executor = ThreadPoolExecutor(max_workers=10)
        # Monitoring clients connected to this bridge (for UI)
        self.monitor_clients: set[web.WebSocketResponse] = set()
        
        # Audio conversion settings
        self.twilio_sample_rate = 8000  # Twilio uses 8kHz
        self.target_sample_rate = 48000  # Your WebSocket expects 48kHz
        
        logger.info(f"Twilio bridge initialized with WebSocket URL: {websocket_url}")
    
    async def handle_twiml(self, request: web.Request) -> web.Response:
        """Handle initial Twilio webhook - return TwiML to connect to WebSocket"""
        # For Twilio webhooks, CallSid is in the POST body, not URL
        if request.method == 'POST':
            data = await request.post()
            call_sid = data.get('CallSid', 'unknown')
        else:
            call_sid = request.match_info.get('call_sid', 'unknown')
        
        logger.info(f"New Twilio call: {call_sid}")
        
        # For ngrok, use the X-Forwarded headers to get the correct host
        forwarded_proto = request.headers.get('X-Forwarded-Proto', 'ws')
        forwarded_host = request.headers.get('X-Forwarded-Host', str(request.host))
        
        # Ensure we use wss:// for secure connections
        ws_proto = 'wss' if forwarded_proto == 'https' else 'ws'
        
        # Generate TwiML response to connect Twilio to our WebSocket endpoint
        twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Say>Connecting you to our AI assistant. Please wait.</Say>
    <Connect>
        <Stream url="{ws_proto}://{forwarded_host}/twilio/stream/{call_sid}">
            <Parameter name="call_sid" value="{call_sid}"/>
        </Stream>
    </Connect>
</Response>"""
        
        logger.info(f"TwiML Stream URL: {ws_proto}://{forwarded_host}/twilio/stream/{call_sid}")
        
        return web.Response(text=twiml, content_type='text/xml')
    
    async def handle_twilio_stream(self, request: web.Request) -> web.WebSocketResponse:
        """Handle Twilio Media Stream WebSocket connection"""
        call_sid = request.match_info.get('call_sid', 'unknown')
        
        # Create WebSocket response for Twilio
        twilio_ws = web.WebSocketResponse()
        await twilio_ws.prepare(request)
        
        logger.info(f"Twilio WebSocket connected for call: {call_sid}")
        
        # Create session for this call
        session = TwilioCallSession(
            call_sid=call_sid,
            twilio_ws=twilio_ws,
            bridge=self
        )
        
        self.active_calls[call_sid] = session
        
        try:
            # Start the session (connects to your WebSocket bridge)
            await session.start()
            
            # Handle Twilio messages
            async for msg in twilio_ws:
                if msg.type == web.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    await session.handle_twilio_message(data)
                elif msg.type == web.WSMsgType.ERROR:
                    logger.error(f"WebSocket error for call {call_sid}: {twilio_ws.exception()}")
                    break
                    
        except Exception as e:
            logger.error(f"Error handling Twilio stream for {call_sid}: {e}", exc_info=True)
        finally:
            # Cleanup
            await session.cleanup()
            if call_sid in self.active_calls:
                del self.active_calls[call_sid]
            logger.info(f"Twilio call ended: {call_sid}")
            
        return twilio_ws
    
    async def start_server(self, host: str = "0.0.0.0", port: int = 8080):
        """Start the Twilio bridge HTTP/WebSocket server"""
        app = web.Application()
        
        # Routes - Support both with and without call_sid in URL
        # Twilio typically sends CallSid in POST body, not URL
        app.router.add_get('/twilio/voice', self.handle_twiml)
        app.router.add_post('/twilio/voice', self.handle_twiml)
        app.router.add_get('/twilio/voice/{call_sid}', self.handle_twiml)
        app.router.add_post('/twilio/voice/{call_sid}', self.handle_twiml)
        app.router.add_get('/twilio/stream/{call_sid}', self.handle_twilio_stream)
        # Monitoring websocket endpoint for test UI
        app.router.add_get('/monitor', self.handle_monitor_ws)
        
        # Serve the test HTML page from this file's directory
        static_dir = str(Path(__file__).parent.resolve())
        app.router.add_static('/', path=static_dir, name='static')
        
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, host, port)
        
        logger.info(f"Starting Twilio bridge server on {host}:{port}")
        await site.start()
        
        # Keep running
        try:
            await asyncio.Event().wait()
        except KeyboardInterrupt:
            logger.info("Shutting down Twilio bridge server")
        finally:
            await runner.cleanup()

    async def handle_monitor_ws(self, request: web.Request) -> web.WebSocketResponse:
        """Accept monitoring websocket connections (for test UI)."""
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.monitor_clients.add(ws)
        logger.info("Monitor client connected")
        try:
            async for _ in ws:
                # This is a passive monitor; no incoming commands are required
                pass
        finally:
            self.monitor_clients.discard(ws)
            logger.info("Monitor client disconnected")
        return ws

    async def _broadcast_to_monitors(self, message: dict) -> None:
        if not self.monitor_clients:
            return
        dead = []
        payload = json.dumps(message)
        for ws in list(self.monitor_clients):
            try:
                await ws.send_str(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.monitor_clients.discard(ws)


class TwilioCallSession:
    """Manages a single Twilio call session bridged to WebSocket"""
    
    def __init__(self, call_sid: str, twilio_ws: web.WebSocketResponse, bridge: TwilioWebSocketBridge):
        self.call_sid = call_sid
        self.twilio_ws = twilio_ws
        self.bridge = bridge
        self.websocket_client: Optional[websockets.WebSocketClientProtocol] = None
        self.stream_sid: Optional[str] = None
        
        # Audio buffering
        self.audio_buffer = []
        self.last_audio_send = 0
        self.min_audio_interval = 0.05  # 50ms minimum between sends
        
        # Tasks
        self._audio_task: Optional[asyncio.Task] = None
        self._message_task: Optional[asyncio.Task] = None
        
        logger.info(f"Created session for call: {call_sid}")
    
    async def start(self):
        """Start the bridge session"""
        try:
            # Connect to your WebSocket bridge
            self.websocket_client = await websockets.connect(self.bridge.websocket_url)
            logger.info(f"Connected to WebSocket bridge for call {self.call_sid}")
            
            # Join room
            room_name = f"twilio-call-{self.call_sid[:8]}"
            await self.websocket_client.send(json.dumps({
                "type": "join_room",
                "room_name": room_name
            }))
            # Notify monitors
            await self.bridge._broadcast_to_monitors({
                "type": "call_started",
                "call_sid": self.call_sid,
                "room_name": room_name
            })
            
            # Start handling messages from your WebSocket
            self._message_task = asyncio.create_task(self.handle_websocket_messages())
            
        except Exception as e:
            logger.error(f"Failed to start session for {self.call_sid}: {e}")
            raise
    
    async def handle_twilio_message(self, data: dict):
        """Handle messages from Twilio"""
        event = data.get('event')
        
        if event == 'connected':
            logger.info(f"Twilio stream connected: {data}")
            
        elif event == 'start':
            self.stream_sid = data.get('streamSid')
            logger.info(f"Twilio stream started: {self.stream_sid}")
            
        elif event == 'media':
            # Handle incoming audio from Twilio
            await self.handle_twilio_audio(data.get('media', {}))
            
        elif event == 'stop':
            logger.info(f"Twilio stream stopped: {self.stream_sid}")
            await self.bridge._broadcast_to_monitors({
                "type": "call_ended",
                "call_sid": self.call_sid
            })
            
    async def handle_twilio_audio(self, media: dict):
        """Convert and forward Twilio audio to WebSocket"""
        if not self.websocket_client:
            return
            
        try:
            # Decode μ-law audio from base64
            audio_payload = media.get('payload', '')
            if not audio_payload:
                return
                
            # Decode base64
            mulaw_bytes = base64.b64decode(audio_payload)
            
            # Convert μ-law to 16-bit linear PCM using our custom decoder
            pcm_8khz_array = ulaw_decode(mulaw_bytes)
            
            # Resample from 8kHz to 48kHz (6x upsampling)
            pcm_48khz_array = resample_audio(pcm_8khz_array, 8000, 48000)
            
            # Convert numpy array to bytes
            pcm_48khz_bytes = pcm_48khz_array.tobytes()
            
            # Buffer audio to avoid overwhelming the WebSocket
            self.audio_buffer.append(pcm_48khz_bytes)
            
            # Send buffered audio at controlled rate
            current_time = time.time()
            if current_time - self.last_audio_send >= self.min_audio_interval:
                if self.audio_buffer:
                    # Combine buffered audio
                    combined_audio = b''.join(self.audio_buffer)
                    self.audio_buffer.clear()
                    
                    # Send to WebSocket bridge as binary
                    await self.websocket_client.send(combined_audio)
                    self.last_audio_send = current_time
                    
        except Exception as e:
            logger.error(f"Error processing Twilio audio: {e}")
    
    async def handle_websocket_messages(self):
        """Handle messages from your WebSocket bridge"""
        try:
            async for message in self.websocket_client:
                if isinstance(message, bytes):
                    # Audio data from agent - send to Twilio
                    await self.send_audio_to_twilio(message)
                else:
                    # Control message (JSON)
                    data = json.loads(message)
                    await self.handle_control_message(data)
                    
        except websockets.exceptions.ConnectionClosed:
            logger.info(f"WebSocket connection closed for {self.call_sid}")
        except Exception as e:
            logger.error(f"Error handling WebSocket messages: {e}")
    
    async def send_audio_to_twilio(self, audio_data: bytes):
        """Convert and send audio to Twilio"""
        try:
            # Convert from 48kHz 16-bit PCM to 8kHz μ-law for Twilio
            
            # Convert bytes to numpy array
            pcm_48khz_array = np.frombuffer(audio_data, dtype=np.int16)
            
            # Downsample from 48kHz to 8kHz
            pcm_8khz_array = resample_audio(pcm_48khz_array, 48000, 8000)
            
            # Convert to μ-law using our custom encoder
            mulaw_bytes = ulaw_encode(pcm_8khz_array)
            
            # Chunk into ~20ms frames (160 samples for 8kHz μ-law)
            chunk_size = 160  # bytes, since μ-law is 1 byte per sample
            for i in range(0, len(mulaw_bytes), chunk_size):
                chunk = mulaw_bytes[i:i+chunk_size]
                if not chunk:
                    continue
                audio_base64 = base64.b64encode(chunk).decode('utf-8')
                media_message = {
                    "event": "media",
                    "streamSid": self.stream_sid,
                    "media": {"payload": audio_base64}
                }
                await self.twilio_ws.send_str(json.dumps(media_message))
            
        except Exception as e:
            logger.error(f"Error sending audio to Twilio: {e}")
    
    async def handle_control_message(self, data: dict):
        """Handle control messages from WebSocket bridge"""
        msg_type = data.get('type')
        
        if msg_type == 'transcription':
            # Forward transcription to test interface (if needed)
            logger.info(f"Transcription - {data.get('speaker')}: {data.get('text')[:100]}...")
            # Broadcast to monitor clients
            await self.bridge._broadcast_to_monitors({
                "type": "transcription",
                "speaker": data.get('speaker'),
                "text": data.get('text'),
                "is_final": data.get('is_final', True),
                "call_sid": self.call_sid
            })
            
        elif msg_type == 'room_joined':
            logger.info(f"Joined room: {data.get('room_name')}")
            
        elif msg_type == 'participant_joined':
            logger.info(f"Participant joined: {data.get('participant_id')}")
            
        elif msg_type == 'error':
            logger.error(f"WebSocket error: {data.get('message')}")
    
    async def cleanup(self):
        """Clean up the session"""
        logger.info(f"Cleaning up session for {self.call_sid}")
        
        # Cancel tasks
        if self._message_task:
            self._message_task.cancel()
            try:
                await self._message_task
            except asyncio.CancelledError:
                pass
        
        # Leave room and close WebSocket
        if self.websocket_client:
            try:
                await self.websocket_client.send(json.dumps({"type": "leave_room"}))
                await self.websocket_client.close()
            except Exception as e:
                logger.error(f"Error closing WebSocket: {e}")
        
        # Clear Twilio connection
        if self.twilio_ws and not self.twilio_ws.closed:
            await self.twilio_ws.close()


def main():
    """Main entry point"""
    import argparse
    
    parser = argparse.ArgumentParser(description='Twilio to WebSocket Bridge')
    parser.add_argument('--host', default='0.0.0.0',
                       help='Host to bind to (default: 0.0.0.0)')
    parser.add_argument('--port', type=int, default=8089,
                       help='Port to listen on (default: 8089)')
    parser.add_argument('--websocket-url', default='ws://localhost:8765',
                       help='WebSocket bridge URL (default: ws://localhost:8765)')
    
    args = parser.parse_args()
    
    logger.info("Starting Twilio to WebSocket Bridge")
    logger.info(f"Configuration: Host={args.host}, Port={args.port}, WebSocket={args.websocket_url}")
    
    bridge = TwilioWebSocketBridge(websocket_url=args.websocket_url)
    
    try:
        asyncio.run(bridge.start_server(args.host, args.port))
    except KeyboardInterrupt:
        logger.info("Shutting down Twilio bridge")
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()