# FabInsight: 5-minute demo video script

Target length 4:45 to 5:00. Record the screen with QuickTime (Cmd+Shift+5, "Record Selected Portion"), 1080p,
browser zoom about 110% so text is readable. Upload to YouTube as Unlisted and paste the link into the report.

## Before you press record (2 minutes)
1. `brew services start postgresql@14`, then `./db/setup_db.sh` if you have not run it on this machine.
2. `streamlit run streamlit_app.py`, open http://localhost:8501.
3. Pick the answer engine you will show. For the freehand question you need Claude or Gemini with a key pasted in.
   Do one dry run of every question so you know the answers are right.
4. Click "Clear conversation" so the chat starts empty. Close other windows and notifications.

## Script

| Time | On screen | Say (read it naturally, do not recite) |
|---|---|---|
| 0:00 | Start screen | "Hi, we are Manju, Jacob and Kieran, and this is FabInsight for CSE 412. It lets you ask plain-English questions about the ACIMS Two-Stage Mini-Fab simulation data and get verified answers from our PostgreSQL database. The data is provided by the Arizona Center for Integrative Modeling and Simulation for research and teaching purposes." |
| 0:30 | Click "Schema and Tools" | "Here is the ER diagram from Phase 1 and the ten tables from Phase 2, about 393 thousand rows. The language model never touches the database. It can only call six tools: schema, metadata search, SQL, compute metric, verify result and visualize. The app logs in with a read-only role, so nothing can be changed." |
| 1:00 | Back to "Ask FabInsight", sidebar | "In the sidebar we can choose Claude, Gemini, or an offline planner that needs no API key. I will use [engine]." |
| 1:15 | Click "Highest turnaround" | "First question from our proposal: which machine has the highest average turnaround? The agent lists its tool calls, and we get an answer, a chart and a green Verified badge." |
| 1:45 | Click "Throughput trend, machine E"; open "SQL that was run" and "Agent steps" | "For a trend, it draws a line chart. Under the answer we can see the exact SQL and each tool the agent called, so nothing is hidden." |
| 2:20 | Click "Idle time: A vs B" | "This compares idle percentage for machines A and B, only for experiments with more than 500 steps. B is idle 52.3% and A 45.9%." |
| 2:45 | Click "Stage 2 bottleneck" | "The bottleneck is the machine with the lowest throughput per queued job. Machine E in Stage 2." |
| 3:10 | Type a freehand question (Claude or Gemini only), for example: "Which Stage 1 machine is idle the most?" | "And because this is a real language model, we can ask something that was not on our list." |
| 3:40 | Click "Transducer vs run log" | "Here the app cross-checks two sources: the transducer readings and the run log. Both say 2,222.09, and the verification step confirms it." |
| 4:00 | Click "Dashboard" | "The dashboard shows the whole factory at a glance: idle time, turnaround, bottleneck and jobs, plus a trend explorer for any machine and experiment." |
| 4:25 | Click "Data Explorer", choose transducer_reading | "And the data explorer lets us browse every table, filter by experiment and download a CSV." |
| 4:40 | Back to start screen | "To summarize: FabInsight turns plain English into verified, read-only SQL answers, with 34 automated tests behind it. The code and database dump are on GitHub, linked in our report. Thanks for watching." |

## Tips
* If an API call is slow or fails, switch the sidebar to "Offline demo planner" and ask the example buttons instead.
* Say the machine and experiment names out loud; graders listen for them.
* Keep the mouse still while talking. Click, then explain.
