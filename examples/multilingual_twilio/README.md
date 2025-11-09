# Twilio to WebSocket Bridge

This bridge allows you to connect Twilio Voice calls to your existing WebSocket/LiveKit infrastructure, demonstrating how any telephony provider can integrate with your AI call center system through WebSocket.

## Architecture

```
Twilio Phone Call → Twilio Media Stream → Bridge Server → Your WebSocket Bridge → LiveKit → AI Agent
                                             ↓
                                     Test HTML Interface
```

## Features

- **Complete Audio Bridge**: Converts between Twilio's 8kHz μ-law and your system's 48kHz PCM
- **Real-time Transcriptions**: Displays live transcriptions from both customer and agent
- **Production Ready**: Includes buffering, rate limiting, and error handling
- **Test Interface**: Beautiful HTML dashboard for monitoring calls and transcriptions
- **Vendor Agnostic**: Demonstrates WebSocket integration pattern for any telephony provider

## Setup Instructions

### 1. Install Dependencies

```bash
cd twilio
pip install -r requirements.txt
```

### 2. Start Your Existing Services

Make sure your existing services are running:
```bash
# Terminal 1: LiveKit Server
livekit-server --dev --config ../config/livekit.yaml

# Terminal 2: WebSocket Bridge
python ../src/websocket_bridge.py

# Terminal 3: AI Agent
python ../src/call_center_agent.py
```

### 3. Start the Twilio Bridge

```bash
python twilio_websocket_bridge.py --port 8080 --websocket-url ws://localhost:8765
```

### 4. Expose Your Server (for testing)

Since Twilio needs to reach your server, use ngrok:
```bash
ngrok http 8080
```

Copy the HTTPS URL provided by ngrok (e.g., `https://abc123.ngrok.io`)

### 5. Configure Twilio

In your Twilio Console:
1. Go to Phone Numbers → Manage → Active Numbers
2. Select your phone number
3. In the Voice Configuration section:
   - Set "A call comes in" webhook to: `https://YOUR_NGROK_URL/twilio/voice/{CallSid}`
   - Method: HTTP POST
   - Save the configuration

### 6. Test the System

1. Open the test interface: `http://localhost:8080/test_twilio.html`
2. Click "Start Monitoring" to connect to the WebSocket bridge
3. Call your Twilio phone number
4. Watch live transcriptions appear in the interface!

## How It Works

### Audio Flow

1. **Incoming (Customer → Agent)**:
   - Twilio sends 8kHz μ-law audio in base64-encoded chunks
   - Bridge decodes and converts to 16-bit PCM
   - Resamples from 8kHz to 48kHz (6x upsampling)
   - Forwards to your WebSocket bridge as binary data

2. **Outgoing (Agent → Customer)**:
   - Receives 48kHz 16-bit PCM from WebSocket bridge
   - Downsamples to 8kHz
   - Converts to μ-law format
   - Base64 encodes and sends to Twilio

### Message Protocol

The bridge follows your existing WebSocket protocol exactly:

**Control Messages**:
```json
{
    "type": "join_room",
    "room_name": "twilio-call-abc12345"
}

{
    "type": "transcription",
    "text": "Hello, how can I help you?",
    "speaker": "agent",
    "participant_id": "agent-123",
    "is_final": true
}
```

**Audio Messages**:
- Binary WebSocket frames containing 48kHz 16-bit PCM audio

## Configuration Options

### Command Line Arguments

```bash
python twilio_websocket_bridge.py \
    --host 0.0.0.0 \              # Server bind address
    --port 8080 \                 # Server port
    --websocket-url ws://localhost:8765  # Your WebSocket bridge URL
```

### Environment Variables

Create a `.env` file for production:
```env
WEBSOCKET_BRIDGE_URL=ws://localhost:8765
TWILIO_BRIDGE_PORT=8080
LOG_LEVEL=INFO
```

## Production Deployment

### Using Docker

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
CMD ["python", "twilio_websocket_bridge.py"]
```

### Security Considerations

1. **Authentication**: Add Twilio signature validation:
```python
from twilio.request_validator import RequestValidator

validator = RequestValidator(auth_token)
if not validator.validate(url, post_vars, signature):
    return web.Response(status=403)
```

2. **HTTPS**: Always use HTTPS in production
3. **Rate Limiting**: Implement per-IP rate limiting
4. **Monitoring**: Add health checks and metrics

## Monitoring & Debugging

### Logs

The bridge creates detailed logs in `logs/twilio_bridge.log`:
- Audio conversion metrics
- Connection lifecycle events
- Transcription flow
- Error details

### Test Interface Features

- **Live Transcriptions**: See real-time speech-to-text from both sides
- **Connection Status**: Visual indicators for system health
- **Message Counter**: Track total messages processed
- **System Logs**: Live debug output
- **Export**: Download transcriptions as JSON

## Troubleshooting

### Common Issues

1. **No Audio from Agent**:
   - Check WebSocket bridge is running
   - Verify LiveKit server is accessible
   - Check audio format conversion logs

2. **Transcriptions Not Appearing**:
   - Ensure AI agent is running
   - Check WebSocket message logs
   - Verify room join was successful

3. **Twilio Connection Fails**:
   - Verify ngrok is running and URL is correct
   - Check Twilio webhook configuration
   - Look for errors in Twilio console

### Debug Mode

Enable debug logging:
```python
logging.basicConfig(level=logging.DEBUG)
```

## Extending for Other Providers

This bridge demonstrates the WebSocket integration pattern. To adapt for other providers:

1. **Modify Audio Conversion**:
   - Change sample rates in `handle_provider_audio()`
   - Adjust codec (μ-law, A-law, G.711, etc.)

2. **Update Protocol**:
   - Modify TwiML generation to provider's format
   - Adjust WebSocket message handling

3. **Add Provider-Specific Features**:
   - DTMF tone detection
   - Call transfer handling
   - Recording integration

## API Reference

### Twilio Endpoints

- `POST /twilio/voice/{call_sid}` - Initial webhook, returns TwiML
- `WS /twilio/stream/{call_sid}` - Media stream WebSocket

### WebSocket Bridge Protocol

Your existing protocol is maintained:
- Binary frames: 48kHz 16-bit PCM audio
- Text frames: JSON control messages

## Performance

- Handles multiple concurrent calls
- <50ms audio latency
- Automatic buffering and rate limiting
- Efficient audio resampling

## License

Same as your main project
## Quick Start Scripts

- Windows: `twilio/windows.bat`
  - Starts LiveKit, WS Bridge, AI Agent, Twilio Bridge (reads `.env` for `TWILIO_BRIDGE_PORT` and `WEBSOCKET_BRIDGE_URL`)
  - Use `twilio/stop-all.bat` to clean up all related processes and free ports

- Linux/Mac: `twilio/linux.sh`
  - Same stack and behavior; reads `.env` and supports optional ngrok

Environment variables in `.env` (optional):
```
TWILIO_BRIDGE_PORT=8089
WEBSOCKET_BRIDGE_URL=ws://localhost:8765
```

Defaults are used if variables are not set.
