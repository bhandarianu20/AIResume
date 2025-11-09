# call_center_agent.py
import asyncio
import os
import sys
import logging
from pathlib import Path
from dotenv import load_dotenv
from typing import Dict, Any, Optional
from livekit.agents import (
    Agent, AgentSession, JobContext, WorkerOptions, cli, function_tool, RoomInputOptions
)
from livekit.plugins import azure, openai, silero
from livekit.api import AccessToken, VideoGrants
from livekit import rtc
import json

# Production logging configuration
def setup_logging(level: str = "INFO") -> logging.Logger:
    """Setup production logging with proper formatting"""
    log_level = getattr(logging, level.upper(), logging.INFO)
    
    # Create logs directory if it doesn't exist
    Path("logs").mkdir(exist_ok=True)
    
    # Configure handlers
    handlers = [logging.StreamHandler(sys.stdout)]
    
    # Try to add file handler, but don't fail if permission denied
    try:
        file_handler = logging.FileHandler('logs/call_center_agent.log', mode='a')
        handlers.append(file_handler)
    except (PermissionError, IOError) as e:
        print(f"Warning: Could not create log file: {e}. Logging to console only.")
    
    # Configure logging
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=handlers
    )
    
    return logging.getLogger(__name__)

# Load environment variables with fallbacks
def load_config() -> None:
    """Load and validate configuration from environment"""
    env_file = os.getenv('ENV_FILE', '.env')
    load_dotenv(env_file)
    
    # Validate required environment variables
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

class CallCenterAgent:
    """Production-ready call center agent with comprehensive functionality"""
    
    def __init__(self):
        # In production, this would connect to a real database
        self.customer_data = {}  # TODO: Replace with database connection
        self.call_routing = {
            "billing": os.getenv('BILLING_PHONE', "+1234567890"),
            "support": os.getenv('SUPPORT_PHONE', "+1234567891"), 
            "sales": os.getenv('SALES_PHONE', "+1234567892")
        }
        logger.info("CallCenterAgent initialized successfully")
    
    @function_tool
    async def lookup_customer_info(self, phone_number: str) -> Dict[str, Any]:
        """Look up customer information by phone number"""
        try:
            logger.info(f"Looking up customer info for phone: {phone_number}")
            
            # In production, this would query a real database
            # For now, using mock data with enhanced structure
            customer = self.customer_data.get(phone_number, {
                "name": "Valued Customer",
                "account_status": "active",
                "last_interaction": "Never",
                "preferences": {"language": "en", "contact_method": "phone"},
                "account_type": "standard"
            })
            
            logger.info(f"Customer lookup successful for {phone_number}")
            return customer
            
        except Exception as e:
            logger.error(f"Error looking up customer {phone_number}: {e}")
            return {"name": "Customer", "account_status": "unknown", "error": "Lookup failed"}
    
    @function_tool
    async def transfer_to_department(self, department: str) -> Dict[str, str]:
        """Transfer call to specific department"""
        try:
            logger.info(f"Attempting to transfer call to department: {department}")
            
            department_lower = department.lower()
            if department_lower not in self.call_routing:
                available_depts = ", ".join(self.call_routing.keys())
                logger.warning(f"Invalid department requested: {department}")
                return {
                    "status": "error", 
                    "message": f"Department '{department}' not found. Available departments: {available_depts}"
                }
            
            phone_number = self.call_routing[department_lower]
            logger.info(f"Successfully initiated transfer to {department} ({phone_number})")
            
            return {
                "status": "transferring", 
                "department": department,
                "phone_number": phone_number,
                "message": f"Transferring you to {department.title()}. Please hold while I connect you."
            }
            
        except Exception as e:
            logger.error(f"Error transferring to department {department}: {e}")
            return {"status": "error", "message": "Transfer failed due to system error"}
    
    @function_tool
    async def log_interaction(self, customer_phone: str, summary: str, category: str) -> Dict[str, str]:
        """Log customer interaction with enhanced metadata"""
        try:
            import time
            from datetime import datetime
            
            interaction_id = f"INT_{int(time.time())}_{hash(customer_phone) % 10000}"
            timestamp = datetime.utcnow().isoformat()
            
            # In production, this would write to a database or logging system
            interaction_record = {
                "interaction_id": interaction_id,
                "customer_phone": customer_phone,
                "summary": summary,
                "category": category,
                "timestamp": timestamp,
                "agent_type": "ai_voice_agent"
            }
            
            logger.info(f"Logged interaction {interaction_id} for {customer_phone}: {summary} [{category}]")
            
            # TODO: In production, persist to database
            # await self.db.save_interaction(interaction_record)
            
            return {
                "status": "logged", 
                "interaction_id": interaction_id,
                "timestamp": timestamp
            }
            
        except Exception as e:
            logger.error(f"Error logging interaction for {customer_phone}: {e}")
            return {"status": "error", "message": "Failed to log interaction"}

agent_instance = CallCenterAgent()

async def entrypoint(ctx: JobContext):
    """Production-ready entry point for the call center agent"""
    try:
        logger.info(f"Starting agent session for room: {ctx.room.name}")
        # Respect room routing: skip Myntra-prefixed rooms so the Myntra supervisor can take them
        try:
            rn = (ctx.room.name or "").lower()
            if rn.startswith("easebuzz-"):
                logger.info("Room is reserved for Myntra supervisor; skipping in classic agent")
                return
        except Exception:
            pass
        
        # Connect to the room with timeout
        await asyncio.wait_for(ctx.connect(), timeout=30.0)
        logger.info(f"Agent successfully connected to room: {ctx.room.name}")
        
        # Get company name from environment for personalization
        company_name = os.getenv('COMPANY_NAME', 'Acme Corp')
        
        # Create agent with enhanced production instructions
        agent = Agent(
            instructions=f"""You are a professional AI voice assistant for {company_name}'s customer service center.

CORE RESPONSIBILITIES:
1. Greet callers warmly and professionally using {company_name}'s name
2. Quickly identify customer needs through active listening and clarifying questions  
3. Provide accurate information and practical solutions
4. Transfer calls to appropriate departments when specialized help is needed
5. Log all interactions with detailed summaries for quality assurance

COMMUNICATION GUIDELINES:
• Use a warm, professional, and empathetic tone
• Keep responses concise but comprehensive
• Ask clarifying questions to understand customer needs
• Acknowledge customer concerns and validate their feelings
• Provide clear next steps and set expectations
• Always end with asking if there's anything else you can help with

ESCALATION PROTOCOL:
• Transfer to billing for payment issues, account charges, or billing inquiries
• Transfer to support for technical issues, troubleshooting, or service problems  
• Transfer to sales for new services, upgrades, or product information
• Before transferring, summarize the customer's issue and let them know what to expect

QUALITY STANDARDS:
• Always be patient and courteous, even with upset customers
• Never make promises you cannot keep
• If you don't know something, admit it and offer to find out or transfer
• Maintain customer privacy and handle information confidentially""",
            
            tools=[
                agent_instance.lookup_customer_info,
                agent_instance.transfer_to_department,
                agent_instance.log_interaction
            ]
        )
    
        # Configure session with production-optimized settings
        logger.info("Configuring agent session with production settings")
        
        session = AgentSession(
            # Voice Activity Detection - tuned for call center environment
            vad=silero.VAD.load(),
            
            # Speech-to-Text - high accuracy for customer service
            stt=azure.STT(
                speech_key=os.getenv("AZURE_SPEECH_KEY"),
                speech_region=os.getenv("AZURE_SPEECH_REGION")
            ),
            
            # LLM for conversational AI
            llm=openai.LLM.with_azure(
                azure_deployment=os.getenv('AZURE_OPENAI_DEPLOYMENT'),
                azure_endpoint=os.getenv('AZURE_OPENAI_ENDPOINT'),
                api_version=os.getenv('AZURE_OPENAI_API_VERSION'),
                api_key=os.getenv("AZURE_OPENAI_KEY"),
            ),
            
            # Text-to-Speech - professional voice
            tts=azure.TTS(
                speech_key=os.getenv("AZURE_SPEECH_KEY"),
                speech_region=os.getenv("AZURE_SPEECH_REGION"),
            ),
            
            # Production-optimized timing parameters
            min_endpointing_delay=float(os.getenv('MIN_ENDPOINTING_DELAY', '0.4')),
            max_endpointing_delay=float(os.getenv('MAX_ENDPOINTING_DELAY', '6.0')),
            agent_false_interruption_timeout=float(os.getenv('FALSE_INTERRUPTION_TIMEOUT', '4.0')),
            user_away_timeout=float(os.getenv('USER_AWAY_TIMEOUT', '30.0')),
        )
        
        logger.info("Starting agent session")
        await session.start(agent=agent, room=ctx.room)
        
        # Generate personalized initial greeting
        company_name = os.getenv('COMPANY_NAME', 'Acme Corp')
        greeting_instructions = f"""Greet the caller professionally as a {company_name} customer service representative. 
        Welcome them warmly, introduce yourself as an AI assistant, and ask how you can help them today. 
        Keep the greeting friendly but professional and under 10 seconds."""
        
        logger.info("Generating initial greeting")
        await session.generate_reply(instructions=greeting_instructions)
        logger.info("Agent session started successfully and initial greeting sent")
        
    except asyncio.TimeoutError:
        logger.error("Timeout error during agent initialization")
        raise
    except Exception as e:
        logger.error(f"Unexpected error in agent entrypoint: {e}", exc_info=True)
        raise

if __name__ == "__main__":
    logger.info("Starting Call Center Agent in production mode") 
    logger.info(f"Environment: {os.getenv('ENV', 'development')}")
    
    # Create worker options for production
    worker_options = WorkerOptions(
        entrypoint_fnc=entrypoint,
    )
    
    try:
        # Use LiveKit's built-in CLI system
        cli.run_app(worker_options)
    except KeyboardInterrupt:
        logger.info("Shutting down gracefully due to keyboard interrupt")
    except Exception as e:
        logger.error(f"Fatal error starting agent: {e}", exc_info=True)
        sys.exit(1)
