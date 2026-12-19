# Research notes - 19 Dec 2026

What other SDR and scanner users do, and what it means for this app.

## Web dashboards people use for scanners
- **Rdio Scanner** is the community favourite for a web/phone front end. It takes the per-call recordings from Trunk Recorder, SDRTrunk or RTLSDR-Airband and presents them like a real hardware scanner, with talkgroup selection and a mobile app. Our overview page borrows its ideas (calls as a timeline, per-system panels) without needing a second server.
- **Trunk Recorder** is lighter on CPU than SDRTrunk and records every call to its own file. Worth knowing if the Mac ever struggles. SDRTrunk stays for now because it already works here and plays live.
- **OpenMHz / Broadcastify Calls** are the hosted versions of the same idea.

## Toronto P25 (Fire / Paramedics) - what experienced listeners say
- The control channel is P25 Phase I; voice is Phase II TDMA. Set the system up as Phase I and SDRTrunk decodes the Phase II voice channels automatically.
- Simulcast sites need LSM/CQPSK (we use CQPSK on the nightly).
- Covering all four simulcast towers takes at least two RTL-SDRs; with one dongle the app rotates sites.
- Decoding problems are usually gain and PPM, not software.

## SNOWTO / ROADS Toronto
- RadioReference sid 4104 "Toronto City Services": DMR Tier III Capacity Max.
  - CN Tower site: 939.1375 (control), 937.0125, 938.5125, 938.5375, 938.5625, 938.5875, 939.1625.
  - Scarborough site: 937.050 (control), 937.075, 939.1875, 939.2125.
- Talkgroups (public part): Roads 150, 152, 153, 154, 155, 158, 159 (Ellesmere Yard), 160 (Dump Trucks), 111 (Winter Maintenance Scarborough); Solid Waste 100-104; Corporate Security 200-202.
- Both sites fit one 2.4 MHz dongle window, so the ROADS row now decodes both in one SDRTrunk run.
- SDRTrunk users report Capacity Max decoding works on the nightly but can lose sync now and then.

## Walkie-talkies, malls and bars
- **FRS/GMRS 1-22** (462/467 MHz) are the channels every blister-pack radio uses: Motorola Talkabout, Cobra, Midland, DeWalt. Canada uses the same 22 channels; there are no extra Canadian variants. MURS is not licence-free in Canada.
- **Privacy codes** are CTCSS tones numbered 1-38 the same way on all of those brands (67.0 = 1 ... 82.5 = 6 ... 103.5 = 13 ... 250.3 = 38). DCS codes 39+ are numbered differently by each brand. The app now shows the code beside each decoded tone.
- **Malls, security and most stores** run licensed business channels (and the "dot" itinerant channels). Listening is fine; transmitting needs that licence.
- **Bars and restaurants** often use FRS walkies. FRS is licence-exempt in Canada, but only on certified FRS radios (Category I equipment, RSS-210). The UV-32 is not one, so a cheap certified FRS radio on the right channel and code is the legal way to talk to them.
- Motorola DTR/DLR radios (900 MHz frequency hopping) cannot be followed by a scanner.

## Design reference
- D-Tools Cloud: a modern web app with a fixed left sidebar, a page title in the top bar, calm cards and one accent colour, usable on Mac, PC and tablet. The /ops page follows that layout over the classic app.
