# kcauto_custom

### ***Latest download(2026/10/30)*** [***here***](https://github.com/XVs32/kcauto_custom/releases/tag/v4.0.0) 

***Warnning*** : Althought kcauto_custom could theoretically run on Windows, it was originally made for Linux, I might or might not fix any compatibility issues.

**[kcauto_custom](https://github.com/XVs32/kcauto_custom)** is a customized version of an archived project [kcauto](https://github.com/perryhuynh/kcauto) that includes additional features and functionality.  
In comparison with **kcauto**, **kcauto_custom** is less flexible while being more automatic for easy daily use.  
Executable file is provided for those don't want to build their own python env.  
User can setup their fleet and equipment configuration in [Noro6](https://noro6.github.io/kc-web/#/aircalc), then excute the plan with kcauto_custom.  
This tool is designed to help users automate repetitive tasks such as Expedition, Combat, PvP, Repair & Resupply, ultimately saving time and improving efficiency. 

<img width="1340" height="1080" alt="image" src="https://github.com/user-attachments/assets/c5c4f4eb-55d4-4842-8502-7cd3efa4226a" />

---

> ### Disclaimer

> kcauto_custom is meant for educational purposes only. Botting is against the rules and prolonged usage of kcauto_custom may result in your account being banned. The developer of kcauto_custom takes no responsibility for repercussions related to the usage of kcauto_custom. You have been warned!

> Although unlikely, users may lose ships and equipment when using kcauto_custom to conduct combat sorties. While kcauto_custom has been painstakingly designed to reduce the chances of this happening, the developer of kcauto_custom does not take responsibility for any loss of ships and/or resources.

### Original features form kcauto

* Expedition &mdash; automate expeditions
* PvP Module &mdash; automate PvP
* Combat Module &mdash; automate combat sorties
* LBAS Module &mdash; automatic LBAS management
* Ship Switcher Module &mdash; automatic switching of ships based on specified criteria between combat sorties
* Fleet Switcher Module &mdash; automatic switching of fleet presets for PvP and combat sorties
* Quests Module &mdash; automatic quest management
* Repair & Resupply Modules &mdash; automatic resupply and repair of fleet ships
* Stats &mdash; keeps stats on various actions performed
* Click Tracking &mdash; optional tracking of clicks done by kcauto
* Scheduled and manual sleeping and pausing of individual modules or entire script
* Automatic catbomb and script recovery
* Random variations in navigation, timers, and click positions to combat bot detection

### Features form kcauto_custom

* Executable file &mdash; No more Python struggle
* CUI(Character User Interface) for daily use cases
* Web UI &mdash; watch what kcauto is doing and what comes next, start/stop it and edit the config in a browser (see [Web UI](#web-ui))
* Akashi repair Module &mdash; Repair ships with akashi
* Factory Module &mdash; Runs daily develop and ship building 
* Noro6 support &mdash; Plan your fleet and equipment setup in Noro6, kcauto_custom runs it for you
* Equipment Switcher module &mdash; automatic switching of equipment presets for PvP, combat and expedition
* Sortie mdoe: Auto &mdash; Automatically complete daily/weekly/monthly quest (KC3 is needed)
* Expedition mode: Auto &mdash; Self balance expedition with auto ship switch
* Support for 7-4, events
* Bug fix(Fleet Switcher Module, interaction_mode, quest handling, LBAS Module etc.)

### Web UI

A browser dashboard that runs next to the CUI (both can be used, the CUI is not replaced).

* **Monitor** &mdash; the current phase, an "up next" timeline with countdowns (expedition returns, sorties, docks, scheduler rules), fleets, stats/resources and a live log
* **Control** &mdash; start, stop, restart, pause and resume kcauto
* **Config** &mdash; edit `configs/config_cui.json` with the same validation as the CUI. Saving while kcauto runs is picked up on its next loop for combat, expedition, PvP, quest and scheduler settings; other settings need a restart ("Save and restart")
* The interface is in Chinese by default, with a 中 / EN switch

Start it from the kcauto_custom folder:

```
./kcauto_web                       # packaged (kcauto_web.exe on Windows)
uv run python kcauto/kcauto_web.py # from source
```

Then open http://127.0.0.1:8765/ . Like the CUI, it starts kcauto with `--cli --cfg <config name>` (`bin/kcauto_custom/kcauto_custom` when it exists, otherwise `python kcauto`).

Options:

| Option | Default | |
|---|---|---|
| `--host` | `127.0.0.1` | Address to listen on |
| `--port` | `8765` | Port to listen on |
| `--config` | `configs/config_cui.json` | Config file to edit and run |
| `--template` | `template/configs/config_cui.json` | Template used for keys missing from the config |
| `--token` | `KCAUTO_WEB_TOKEN` | Access token. When `--host` is not a loopback address and no token is given, one is generated and printed in the URL |
| `--autostart` | off | Start kcauto right away |
| `--debug-output` | off | Start kcauto with `--debug-output` |

> Anyone who can reach the web UI can control your game account. Keep the default `127.0.0.1` unless you know what you are doing, and never expose it without a token.

---

## [Wiki page](https://xvs32.github.io/kcauto_custom/)

*You will need a github account for the following*
### [Wishing pool](https://github.com/XVs32/kcauto_custom/discussions/categories/ideas): Wish/Idea for new functions
### [Bug report](https://github.com/XVs32/kcauto_custom/issues): Bro, something goes wrong
### [Q&A](https://github.com/XVs32/kcauto_custom/discussions/categories/q-a): How to use this/that?
