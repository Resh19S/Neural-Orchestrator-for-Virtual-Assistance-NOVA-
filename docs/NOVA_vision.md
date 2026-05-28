# NOVA — Why It Exists

---

## The Problem

Every computer user has the same silent frustration.

You know exactly what you want to do. You need to open three apps, search for something, create a folder, set your focus music, and get to work. Instead you spend 90 seconds clicking through windows, alt-tabbing, typing URLs, navigating file explorers.

The computer is fast. The gap between your intention and the computer doing it is not.

Voice assistants were supposed to fix this. They didn't. They became smart speakers that control lights and set timers. They live in a cylinder on your counter, not on your desktop. They have no idea what you're working on. They can't open your apps, manage your files, or read what's on your screen. They treat every interaction as a one-shot query with no memory of the last one.

The assistant problem hasn't been solved for the desktop. NOVA is an attempt to solve it.

---

## What NOVA Is

NOVA is a voice-activated operating layer for your Windows machine.

Not a chatbot. Not a smart speaker. Not a productivity widget.

You speak — or type — a command. NOVA understands what you actually meant, not just what you literally said. It executes on your machine, speaks back, and remembers. The next time you say "open it", it knows what "it" refers to. The next time you say "run work protocol", it fires the exact sequence of actions you recorded for that workflow. The next time you start your machine and say good morning, it asks if you want your usual workspace.

It gets out of the way when you don't need it. It's there instantly when you do.

---

## The Design Philosophy

### Offline First

Every interaction that doesn't require world knowledge happens locally. Your voice never leaves your machine unless you ask a question that requires the internet. Wake word detection is local. Speech recognition is local. Text-to-speech is local. OS commands are local. You can open your apps, manage your files, and run your protocols with the wifi off.

Cloud LLMs (Gemini) are called only when genuinely needed — complex questions, research, screen reading. Even then, the system falls back gracefully if the network is unavailable.

### Speed Over Elegance

A voice assistant that takes 3 seconds to open Notepad has failed. NOVA routes ~80% of commands through a local pattern bank that responds in under 10 Milliseconds. The LLM is a fallback for genuinely ambiguous commands, not a first stop for everything.

The system is designed to feel instant for the things you do most often, and intelligent for the things you do rarely.

### Memory That Actually Works

Most assistants have zero memory beyond the current session. Every interaction starts from scratch. You tell it your name. It forgets. You tell it your folder paths. It forgets.

NOVA keeps everything that matters. Folder paths. App locations. Named workflows. Your preferences. Your search history. What you worked on yesterday. It builds a model of how you work and uses it.

This isn't a gimmick. It's the difference between a tool and an assistant.

### Proactive, Not Passive

An assistant that only reacts when spoken to is a better keyboard shortcut, not an assistant. NOVA watches what you're doing — with your permission, toggleable, never in the background without consent — and offers relevant help before you think to ask.

Reading a research paper? NOVA notices and offers to start a research pipeline. Opened the same three apps for the fifth morning in a row? NOVA offers to set up your workspace automatically.

You stay in flow. NOVA handles the overhead.

---

## The Gap in the Market

There are tools that do pieces of this. Nothing that does all of it.

**Smart speakers (Alexa, Google Home, Siri):**
Consumer devices designed for the living room. No desktop integration. No file access. No memory. Require constant internet. Don't know what you're working on.

**Cloud AI assistants (ChatGPT, Gemini, Copilot):**
Excellent at answering questions. Cannot open your apps, manage your files, run your workflows, or read your screen. Every session is stateless. Data goes to their servers.

**Scripting and automation (AutoHotkey, PowerShell):**
Powerful but inaccessible. Require programming knowledge to set up. No natural language interface. No voice. You build the automation; there's no learning layer.

**OS-level assistants (Cortana, Spotlight):**
Shallow search interfaces. Cannot execute complex multi-step workflows. No personality. No memory. No research capability. Discontinued or deprioritised by their makers.

**Agent frameworks (AutoGPT, LangChain agents):**
Technical tools for developers. Not designed for daily driver use. Unpredictable behaviour. No voice layer. No desktop GUI. No safety for OS-level actions.

NOVA sits in the gap: a personal, local, voice-first operating layer that actually lives on your desktop, learns how you work, and gets smarter every session.

---

## Who It's For

NOVA is built for one primary user: a developer who spends most of their day at a Windows machine, who has too many windows open, too many workflows to remember, and too much friction between "I want to do X" and X being done.

It is personal software in the original sense — software built around one person's habits, preferences, and workflows. Not a general consumer product. Not a SaaS with user tiers.

The design priority is always: does this make Reshal's day faster and less annoying? Everything else is secondary.

That focus is a feature, not a limitation. Software built for a specific person is software that actually fits.

---

## What's Been Built

NOVA today handles:

- Full OS control by voice — apps, files, folders, volume, screenshots, system commands
- Browser automation — search, YouTube, image search, URL shortcuts
- Clipboard operations
- Screen reading with Gemini Vision
- News briefings synthesised from live sources
- Autonomous research pipelines that produce files
- Multi-step agentic task decomposition
- Named protocols — record and replay any workflow
- Named workspaces — snapshot and restore full environments
- Proactive activity monitoring with research suggestions
- Persistent memory across all sessions
- A dual-backend LLM system — local privacy mode and cloud intelligence mode, switchable from the HUD
- A floating glass pill overlay that lives in the corner of your screen

All of this runs on a local Windows machine. Most of it works offline.

---

## What's Coming

### The Memory Upgrade
RAG-based cross-session memory. Every conversation turn, every correction, every command that worked — embedded and retrievable. NOVA stops being a tool that knows your folder paths and starts being a system that knows how you think.

### Self-Improvement
Correction logging + scheduled LoRA fine-tuning on the local model. When NOVA gets something wrong and you correct it, that correction improves the model overnight. The system gets more accurate to your specific vocabulary, your specific commands, your specific machine over time.

### Communication Integration
Gmail and Google Calendar by voice. Draft emails from conversation context. Schedule from what you just discussed. Read your inbox as a briefing. Attach research output directly. The goal is to make the communication layer as natural as the desktop layer already is.

### Parallel Execution
Multiple tasks running simultaneously. "Clean my downloads, research async Python, and open my dev setup" — three threads, all running at once, HUD tracking all three. The architecture supports this. It's the next major release.

### Sub-Agent Specialists
Dedicated micro-models for specific domains — an intent classifier that runs in under 10ms, a file operations engine that needs no LLM at all, a local vision model for screen reading. Each specialist is small, fast, and purpose-built. The router chooses the cheapest path for every command.

---

## The Longer Goal

The vision isn't a better voice search. It's closer to what the word "assistant" actually implies.

An assistant knows your work. Knows your workflows. Anticipates what you need. Handles the overhead so you don't have to. Gets better the longer it works with you.

That's not a product that gets built in a weekend. It's a system that gets incrementally closer to that standard with every feature added, every bug fixed, every session it runs.

NOVA is that process, running.

---

*Built for one desk. Designed to grow.*

*NOVA · v13.0*
