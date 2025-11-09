# Myntra Multi-Agent System - Complete Learnings & Technical Decisions

## Table of Contents
1. [Project Overview](#project-overview)
2. [Core Architecture Decisions](#core-architecture-decisions)
3. [LiveKit 1.2.3 Framework Learnings](#livekit-123-framework-learnings)
4. [Multi-Agent Handoff Implementation](#multi-agent-handoff-implementation)
5. [Indian Speech Pattern Handling (Backchannel)](#indian-speech-pattern-handling-backchannel)
6. [Context Management Strategy](#context-management-strategy)
7. [Performance & Timing Insights](#performance--timing-insights)
8. [Failed Approaches & Why](#failed-approaches--why)
9. [Production Configuration](#production-configuration)
10. [Critical Implementation Patterns](#critical-implementation-patterns)
11. [Future Considerations](#future-considerations)

---

## Project Overview

### System Architecture
- **Multi-agent customer support system** for Myntra using LiveKit 1.2.3, Azure STT/TTS, and OpenAI LLM
- **Agent Types**:
  - Routing Agent: Initial agent that determines customer intent
  - Order Tracking Agent: Handles delivery and order status queries
  - Price Tag Agent: Manages missing price tag issues
  - Seal Tag Agent: Handles authenticity and seal tag concerns
  - Human Agent: Fallback for complex issues

### Technology Stack
```
LiveKit 1.2.3 (WebRTC framework)
├── livekit-agents[azure]==1.2.3
├── livekit-agents[openai]==1.2.3
├── Azure Speech Services (STT/TTS)
├── Azure OpenAI (GPT-4)
└── WebSocket Bridge (Custom)
```

---

## Core Architecture Decisions

### 1. WebSocket Bridge Pattern
**Decision**: Created custom WebSocket bridge between web clients and LiveKit
**Reasoning**:
- LiveKit's browser SDK was complex for simple audio streaming needs
- Needed fine-grained control over audio pipeline
- Required custom UI updates and event handling
- Simplified client implementation to basic WebSocket + Web Audio API

### 2. Agent Immutability
**Decision**: Agents are immutable - create new instances for handoffs
**Reasoning**:
- LiveKit 1.2.3 doesn't support dynamic agent switching within a single Agent instance
- Framework expects agents to be stateless after creation
- Prevents "no activity context found" errors
- Ensures clean state transitions

### 3. Context Separation
**Decision**: Separate ChatContext (conversation) from CustomerContext (business data)
**Reasoning**:
- ChatContext managed by LiveKit for conversation history
- CustomerContext for structured business data (order IDs, products)
- Clean separation of concerns
- Allows independent optimization of each context type

---

## LiveKit 1.2.3 Framework Learnings

### What Works ✅
- `self.session` available in `on_enter()` method
- Returning `(Agent, str)` tuple from function_tool for handoff
- Using `context.userdata` for state management
- Room data publishing via `room.local_participant.publish_data()`
- `session.generate_reply(instructions=...)` in on_enter()
- Native ChatContext support for conversation history

### What Doesn't Work ❌
- Accessing `session.room` directly (AttributeError)
- Calling `generate_reply()` during handoff transition
- Dynamic agent switching within single Agent instance
- Returning strings from `on_enter()` for speech
- Using `asyncio.create_task()` for delayed introduction
- Manual chat history management during conversation

### Critical Discovery: Auto-Introduction Pattern
```python
class SpecialistAgent(Agent):
    async def on_enter(self):
        """Called when agent takes control"""
        if self.context.needs_introduction:
            self.context.needs_introduction = False
            # THIS WORKS! self.session is available here
            self.session.generate_reply(
                instructions="Introduce yourself as the specialist..."
            )
```

---

## Multi-Agent Handoff Implementation

### Session Lifecycle
```
User connects → JobContext created → entrypoint() called
→ Initial agent created → session.start(agent, room)
→ Agent.on_enter() called → self.session available
→ Agent handles conversation → Tool returns new Agent
→ Handoff occurs → New Agent.on_enter() called
```

### Handoff Pattern (Working Solution)
```python
@function_tool
async def transfer_to_specialist(self, context: RunContext) -> Tuple[Agent, str]:
    # Get or create context
    customer_context = context.userdata or CustomerContext()
    
    # Preserve all context
    self.context.copy_to(customer_context)
    customer_context.needs_introduction = True
    
    # Notify UI
    await self._send_agent_change("agent_type", "Agent Name")
    
    # Create new agent with both contexts
    specialist = SpecialistAgent(customer_context, chat_ctx=self.chat_ctx)
    message = "Transferring you to specialist..."
    
    return (specialist, message)  # LiveKit handles the handoff
```

### Key Learning: Agent Handoff Synchronization
**Problem**: "RuntimeError: cannot start agent: an activity is already running"
**Solution**: Proper serialization with asyncio.Lock and handoff state tracking
```python
async with self.handoff_lock:
    if self.handoff_in_progress:
        return False
    self.handoff_in_progress = True
    # Perform handoff
    self.handoff_in_progress = False
```

---

## Indian Speech Pattern Handling (Backchannel)

### The Challenge
Indian users frequently use backchannels like "ha", "ji", "theek hai", "acha" during conversation, which were being misinterpreted as confirmations, causing premature actions.

### v9.2 → v10.0 Evolution

#### Initial Problem (v9.2)
- Protection code existed but never executed
- `awaiting_confirmation` was tied to text detection instead of TTS playback
- Race condition: confirmations accepted before users heard the question

#### Solution (v10.0): TTS-Driven State Machine
```
Phase 0: Question Detection (Text only)
├── State: pending_question = True
└── Action: Wait for TTS to start

Phase 1: Pre-Speech Gap (TTS Start → TTS End)  
├── State: awaiting_confirmation = True, question_asked_time = None
├── Action: Filter ALL ≤2 word utterances as backchannels
└── Special: Hold explicit yes/no for reconfirmation

Phase 2: Safe Confirmation (After TTS End)
├── State: awaiting_confirmation = True, question_asked_time = set
├── Action: Accept explicit confirmations
└── Buffer: 500ms minimum gap after playback
```

### Key Design Decisions

#### Classification Categories
```python
EXPLICIT_YES = {'haan', 'yes', 'okay', 'theek hai', 'ji haan', 'haan ji'}
EXPLICIT_NO = {'nahi', 'na', 'no', 'nope', 'nahi ji'}
AMBIGUOUS_SINGLES = {'ok', 'ji', 'ha', 'k', 'g', 'hmm'}
```
**Decision**: Singles like 'ha' and 'ji' are ambiguous, require compound forms for explicit confirmation
**Reasoning**: Single syllables too prone to misinterpretation in Indian conversational patterns

#### TTS Event Flow with Correlation IDs
```javascript
// Client generates unique ID per TTS playback
const ttsId = `tts_${counter}_${Date.now()}`;
// Tracks through entire pipeline: Client → Bridge → Agent → BackchannelHandler
```
**Reasoning**: Easier debugging and ensures correct event ordering

### Anti-Bounce Protection
```python
def should_allow_transfer(self, target: str, user_text: str = "") -> bool:
    # BYPASS: Explicit user requests (e.g., "सील टैग वाले से कराओ")
    if explicit_request_detected:
        return True
    
    # Regular cooldown for automatic transfers (5 seconds)
    if time_since_last_transfer < 5.0:
        return False
```
**Decision**: Different rules for user-initiated vs automatic transfers
**Reasoning**: Prevents agent ping-ponging while allowing legitimate user requests

---

## Context Management Strategy

### Two-Layer Context Architecture

#### 1. ChatContext (Managed by LiveKit)
- Complete conversation history
- All messages between user and agents
- Automatically maintained by framework
- Passed during handoffs via `chat_ctx=self.chat_ctx`

#### 2. CustomerContext (Application-Managed)
```python
@dataclass
class CustomerContext:
    order_id: Optional[str] = None
    product_ids: list = None
    product_descriptions: list = None
    room: Optional[rtc.Room] = None  # For UI updates
    needs_introduction: bool = False
    
    def copy_to(self, target: 'CustomerContext') -> None:
        """Deep copy all fields to target context"""
```

### Context Preservation Rules
1. Use `context.userdata` for passing data between agents
2. Always create new CustomerContext instance for transfers
3. Use `copy_to()` method to preserve all fields
4. Store room reference for UI notifications
5. Don't rely on Python object references across agents

### Key Learning: Room Reference Management
**Problem**: Need to send UI updates but `session.room` not accessible
**Solution**: Store room in CustomerContext and preserve across transfers
```python
# Initial context
initial_context = CustomerContext(room=ctx.room)
# Preserved in all transfers
self.context.copy_to(customer_context)
```

---

## Performance & Timing Insights

### Response Time Breakdown (Typical)
```
Total Response Time: ~2340ms
├── LLM Generation: ~1823ms (77.9%)
├── TTS Synthesis: ~342ms (14.6%)
├── STT Processing: ~98ms (4.2%)
├── Language Detection: ~45ms (1.9%)
└── Language Switch: ~12ms (0.5%)
```

### VAD (Voice Activity Detection) Latency
- P50: ~500-800ms
- P95: ~1500ms
- P99: ~2000ms
- Spikes: Can reach 2900ms+ (network/processing delays)

### Performance Optimizations Applied
1. **Rate-limited audio forwarding** (50ms minimum between sends)
2. **Buffered audio transmission** (max 10 frames)
3. **Connection pooling** for LiveKit
4. **30-minute session timeout** (increased from 5 minutes)
5. **Ordered message queue** for WebSocket delivery

### Key Decision: Full History vs Summary
**Choice**: Full conversation history preservation
**Reasoning**:
- Customer support needs complete context
- Details matter for issue resolution
- Token cost acceptable for better service
- Avoids information loss that frustrates customers

---

## Failed Approaches & Why

### 1. Supervisor Pattern ❌
```python
class SupervisorAgent(Agent):
    def __init__(self):
        self.agents = {'routing': RoutingAgent(), ...}
    def switch_agent(self, agent_type):
        self.current_agent = self.agents[agent_type]
```
**Why Failed**: LiveKit doesn't support dynamic agent switching

### 2. Direct Room Access ❌
```python
session.room.local_participant.publish_data(...)  # AttributeError!
```
**Why Failed**: AgentSession doesn't expose room attribute

### 3. Generate Reply During Handoff ❌
```python
await context.session.generate_reply("Introduce yourself")
```
**Why Failed**: Session in transition state, cannot schedule speech

### 4. Return String from on_enter ❌
```python
async def on_enter(self):
    return "Hello! I'm your specialist..."
```
**Why Failed**: LiveKit ignores returned strings

### 5. Hardcoded Introduction in Instructions ❌
```python
instructions = "ALWAYS start with: 'Hello, I am...'"
```
**Why Failed**: Unreliable, agent might skip introduction

---

## Production Configuration

### Environment Variables
```bash
# LiveKit Configuration
LIVEKIT_URL=ws://localhost:7880
LIVEKIT_API_KEY=your_key
LIVEKIT_API_SECRET=your_secret

# Azure Services
AZURE_SPEECH_KEY=your_key
AZURE_SPEECH_REGION=your_region
AZURE_OPENAI_ENDPOINT=your_endpoint
AZURE_OPENAI_KEY=your_key
AZURE_OPENAI_DEPLOYMENT=gpt-4

# Performance Tuning
CONNECTION_TIMEOUT=1800  # 30 minutes
MAX_CONNECTIONS=100
AGENT_PROFILE=myntra

# Backchannel Configuration
PRE_SPEECH_WORD_LIMIT=2
TRANSITION_BUFFER_MS=500
CONFIRMATION_WINDOW_MS=2000
FALLBACK_TTS_BUFFER_S=2.0
```

### Deployment Structure
```
web/
├── myntra/                    # Production code
│   ├── src/                   # Source files
│   │   ├── myntra_multi_agent_fixed.py
│   │   ├── backchannel_handler.py
│   │   └── tools/            # Agent tools
│   ├── data/                  # Data files
│   ├── instructions/          # Agent prompts
│   └── deploy/
│       └── windows.bat        # Deployment script
├── bridges/
│   └── websocket_bridge.py   # WebSocket to LiveKit bridge
├── utils/
│   └── vad_timing.py          # VAD timing utilities
└── client/
    └── index_myntra.html      # Web interface
```

---

## Critical Implementation Patterns

### Pattern 1: Agent with Auto-Introduction
```python
class SpecialistAgent(Agent):
    def __init__(self, context: CustomerContext = None, *, 
                 chat_ctx: Optional[ChatContext] = None):
        self.context = context or CustomerContext()
        instructions = self._get_instructions()
        super().__init__(instructions=instructions, chat_ctx=chat_ctx)
    
    async def on_enter(self):
        if self.context.needs_introduction:
            self.context.needs_introduction = False
            self.session.generate_reply(instructions=intro)
```

### Pattern 2: Function Tool with Proper Handoff
```python
@function_tool
async def transfer_to_specialist(self, context: RunContext) -> Tuple[Agent, str]:
    customer_context = context.userdata or CustomerContext()
    self.context.copy_to(customer_context)
    customer_context.needs_introduction = True
    
    await self._send_agent_change("agent_type", "Agent Name")
    
    specialist = SpecialistAgent(customer_context, chat_ctx=self.chat_ctx)
    message = "Transfer message to speak before handoff"
    
    return (specialist, message)  # Critical: return tuple
```

### Pattern 3: UI Notification
```python
async def _send_agent_change(self, agent_type: str, agent_name: str):
    if self.context and self.context.room:
        data = json.dumps({
            "type": "agent_changed",
            "new_agent": agent_type,
            "agent_name": agent_name
        }).encode('utf-8')
        
        await self.context.room.local_participant.publish_data(
            payload=data,
            reliable=True
        )
```

### Pattern 4: Context-Aware Instructions
```python
def _get_instructions(self) -> str:
    prompt = """Base instructions..."""
    
    if self.context.order_id:
        prompt += f"\n\nCurrent Order ID: {self.context.order_id}"
        prompt += "\n\nIMPORTANT: Use this order ID in all function calls"
    
    return prompt
```

---

## Future Considerations

### Potential Improvements
1. **Conversation Summarization**: Reduce context size before transfers
2. **Response Caching**: Cache common responses for faster delivery
3. **Streaming Responses**: Reduce perceived latency with streaming
4. **Voice Cloning**: Consistent voice across all agents
5. **Proactive Monitoring**: Alert on performance degradation
6. **A/B Testing Framework**: Test different prompts and flows

### Known Limitations
1. Cannot have multiple agents active simultaneously
2. Cannot interrupt agent during auto-introduction
3. Context size grows unbounded with conversation length
4. No built-in conversation history pruning
5. TTS events may not always fire (requires fallback)

### Upgrade Path Considerations
When upgrading from LiveKit 1.2.3:
- Test `on_enter()` behavior changes
- Verify `self.session` availability
- Check for new handoff patterns
- Review API deprecations
- Test ChatContext compatibility

### Performance Optimization Opportunities
1. **LLM Optimization** (80% of latency):
   - Smaller models for simple queries
   - Response streaming
   - Parallel processing where possible

2. **TTS Optimization** (15% of latency):
   - Pre-generate common phrases
   - Voice caching
   - Lower quality for non-critical responses

3. **Network Optimization**:
   - Connection pooling
   - Binary protocols where possible
   - Regional deployment

---

## Key Takeaways

### Critical Success Factors
1. **Agent Immutability**: Create new instances for handoffs
2. **on_enter() Pattern**: Use self.session.generate_reply() for auto-introduction
3. **Tuple Returns**: Return (Agent, message) from function tools
4. **Context Preservation**: Both ChatContext and CustomerContext
5. **Room Reference**: Store in context for UI updates
6. **TTS State Machine**: Tie confirmations to playback, not detection
7. **Proper Synchronization**: Use locks for handoff serialization

### Architecture Principles
1. **Separation of Concerns**: Business logic vs conversation history
2. **Framework Alignment**: Work with LiveKit patterns, not against
3. **Defensive Programming**: Fallbacks for missing events
4. **User-Centric Design**: Minimize repetition and friction
5. **Cultural Awareness**: Handle regional speech patterns appropriately

### Development Insights
1. **Test Early**: LiveKit behavior isn't always intuitive
2. **Log Extensively**: Correlation IDs and state transitions crucial
3. **Monitor Performance**: VAD metrics reveal real-world issues
4. **Document Failures**: Failed approaches teach valuable lessons
5. **Version Lock**: LiveKit versions can have breaking changes

---

*Document Version: 1.0*  
*Based on LiveKit: 1.2.3*  
*Last Updated: August 2025*  
*Total Development Time: Multiple iterations over several sessions*  
*Production Status: ✅ Deployed and Operational*