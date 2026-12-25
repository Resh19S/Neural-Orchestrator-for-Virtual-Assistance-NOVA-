# NOVA Voice Assistant - Claude Code Instructions

## Project Overview
You are building NOVA, a voice-activated desktop automation assistant for Windows. The user wants practical automation: opening applications, managing files, controlling Chrome, and executing system commands through voice.

## Technology Stack
- **Speech-to-Text:** OpenAI Whisper (base model, GPU-accelerated)
- **Text-to-Speech:** pyttsx3 (free, offline, Windows voices)
- **Wake Word Detection:** Vosk (free, offline, detects "Nova")
- **LLM:** Google Gemini API (for natural language understanding)
- **OS:** Windows 10/11
- **Python Version:** 3.10+

## Project Structure
```
assistant/
├── main.py                    # Main orchestration
├── config/                    # Configuration files
├── core/                      # Voice & LLM pipeline
├── system_control/            # OS automation
├── skills/                    # Specific capabilities
├── utils/                     # Helpers & logging
└── data/                      # Models & logs
```

## Core Workflow
1. Wake word detector listens for "Nova"
2. Speech recognition captures command (Whisper)
3. Gemini interprets natural language intent
4. Commander routes to appropriate module
5. Action executes (file ops, app launch, etc.)
6. Response generated and spoken (pyttsx3)
7. Loop back to wake word listening

## Code Style Guidelines

### General Principles
- Write clear, production-ready code with error handling
- Add docstrings to all classes and functions
- Use type hints where helpful
- Keep functions focused and small (< 50 lines ideally)
- Prefer composition over inheritance
- Use descriptive variable names

### Error Handling
```python
# Always wrap risky operations
try:
    result = some_operation()
    if not result:
        logger.warning("Operation returned None")
        return default_value
except SpecificException as e:
    logger.error(f"Failed: {e}")
    return fallback_value
```

### Logging
```python
# Use structured logging
import logging
logger = logging.getLogger(__name__)

logger.info(f"✅ Module initialized")
logger.warning(f"⚠️  Unusual condition: {details}")
logger.error(f"❌ Error occurred: {error}")
```

### Configuration
- All settings in `config/config.yaml`
- API keys in `config/api_keys.py` (never hardcoded)
- Use environment variables for sensitive data

## Gemini Integration Guidelines

### When to Use Gemini
- Natural language command interpretation
- Ambiguous command resolution
- Context-aware responses
- Multi-step task planning

### When NOT to Use Gemini
- Simple pattern matching (use regex)
- Direct system commands (use commander patterns)
- File path parsing (use pathlib)
- Wake word detection (use Vosk)

### Gemini API Usage
```python
import google.generativeai as genai

# Configure once at startup
genai.configure(api_key=API_KEY)
model = genai.GenerativeModel('gemini-pro')

# Use for intent extraction
response = model.generate_content(
    f"Extract the intent from: '{user_command}'\n"
    f"Return JSON: {{'action': '...', 'parameters': {{...}}}}"
)
```

## System Control Best Practices

### Application Launching
```python
# Use subprocess for reliability
import subprocess

def open_app(app_name):
    apps = {
        "chrome": "chrome.exe",
        "notepad": "notepad.exe",
        # ... whitelist only
    }
    
    if app_name.lower() in apps:
        subprocess.Popen(apps[app_name])
    else:
        raise ValueError(f"App not whitelisted: {app_name}")
```

### File Operations
```python
from pathlib import Path

# Use pathlib, validate paths
def create_folder(path_str):
    path = Path(path_str).resolve()
    
    # Security: ensure not system folder
    forbidden = [Path("C:/Windows"), Path("C:/Program Files")]
    if any(str(path).startswith(str(f)) for f in forbidden):
        raise PermissionError("Cannot modify system folders")
    
    path.mkdir(parents=True, exist_ok=True)
```

### Browser Automation
```python
# Use selenium for reliability
from selenium import webdriver

def open_chrome_search(query):
    driver = webdriver.Chrome()
    driver.get(f"https://www.google.com/search?q={query}")
```

## Audio Pipeline Patterns

### Recording with Silence Detection
```python
# Record until 2 seconds of silence
def record_until_silence(silence_threshold=500, silence_duration=2.0):
    # Implementation in speech_recognition.py
    pass
```

### Wake Word Detection Loop
```python
# Continuous listening pattern
while True:
    if wake_word_detector.detect():
        command = speech_recognizer.listen()
        response = process_command(command)
        tts.speak(response)
```

## Testing Approach

### Individual Module Testing
Each module has `if __name__ == "__main__"` block for isolated testing:
```python
if __name__ == "__main__":
    # Test this module independently
    test_function()
```

### Integration Testing
Main.py orchestrates everything. Test full pipeline there.

## Dependencies to Install
```bash
pip install openai-whisper
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu118
pip install pyaudio
pip install vosk
pip install pyttsx3
pip install google-generativeai
pip install selenium
pip install pyautogui
pip install pathlib
pip install pyyaml
```

## Security Requirements

### Command Validation
- Whitelist allowed applications
- Validate file paths (no system folders)
- Sanitize user input before execution
- Confirm destructive operations

### API Key Management
```python
# Never commit API keys
# Use environment variables
import os
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
```

## Performance Optimization

### Whisper Speed
- Use base model (good balance)
- Enable GPU with `device="cuda"`
- Use FP16 on GPU: `fp16=True`

### Wake Word Efficiency
- Use small Vosk model (~40MB)
- Low CPU usage (~5%)
- Fast detection (<100ms)

### Gemini Rate Limiting
- Cache common intents
- Use local patterns when possible
- Implement exponential backoff

## User Feedback Patterns
```python
# Always provide clear console feedback
print("🎤 Listening for 'Nova'...")
print("✨ Wake word detected!")
print("🔄 Processing command...")
print("✅ Task completed!")
print("❌ Error: Could not open application")
```

## Common Pitfalls to Avoid

1. **Don't hardcode paths** - use Path() and user directories
2. **Don't skip error handling** - always try/except risky ops
3. **Don't block the main thread** - use async for long operations
4. **Don't ignore user feedback** - always confirm actions
5. **Don't over-engineer** - simple working code > complex elegant code
6. **Don't call Gemini unnecessarily** - use local patterns first
7. **Don't forget cleanup** - close audio streams, terminate processes

## Development Priority

### Phase 1 (Now)
- [x] wake_word.py
- [x] speech_recognition.py
- [ ] tts.py
- [ ] llm_manager.py (Gemini)
- [ ] commander.py

### Phase 2
- [ ] windows_control.py
- [ ] apps.py
- [ ] browser.py
- [ ] file_manager.py

### Phase 3
- [ ] main.py integration
- [ ] Error handling & logging
- [ ] Configuration system

### Phase 4
- [ ] Skills (weather, math, etc.)
- [ ] Context management
- [ ] Testing & refinement

## Questions to Ask Before Implementation

1. Does this need Gemini or can local logic handle it?
2. Is this operation safe? (file ops, system commands)
3. What happens if this fails? (error handling)
4. How will the user know what happened? (feedback)
5. Is this Windows-specific or cross-platform?

## Remember
- **Practical over perfect** - working features beat elegant code
- **User experience matters** - clear feedback, fast responses
- **Security first** - validate everything before execution
- **Keep it simple** - don't over-complicate the architecture

## Linux Port (`linux/`)
NOVA is being ported to Fedora 44 / GNOME 50 on Wayland. Read `docs/plans_linux.md` (vision, status, next steps), `linux/DESIGN.md` and the "Linux Port" section of `CONTEXT.md` first.
- Put all Linux-only code in `linux/`. Leave the Windows code in the repo root unchanged.
- Brain: local Qwen3.5 4B via llama.cpp (`linux/bin/nova-brain`, port 8090). Gemini only through the **free-tier key**, capped; never read the prepaid key.
- Desktop control: computer-use-linux over MCP (`linux/system_control/cul.py`). Apps from `.desktop` entries, files via `gio`, volume via `wpctl`, clipboard via `wl-clipboard`.
- Front ends call `Commander.handle()` (records the turn), not `process()`.
- Never run long brain tests on the RX 6500 (it overheats and powers the laptop off): start the brain with `NOVA_BRAIN_DEVICE=Vulkan0 NOVA_BRAIN_MEM=6G`.
- Tests: `pytest linux` (unit), `python3 linux/bench/capabilities.py` (routing, nothing executed), `python3 linux/bench/live_system.py` (real, reversible actions).
- The user pushes to GitHub manually; commit locally.
