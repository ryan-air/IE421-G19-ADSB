# The missing reply

**Recovering ADS-B broadcasts over Chicago**

This script follows the five-minute presentation. The video, rehearsal player and printable notes are distributed separately. You can [check the measurements](DEMO_EVIDENCE.md) or try the [dashboard walkthrough](bench/group05/README.md#helicopter-demo-script) with the files in this repository.

If you have the local presentation bundle, open `build/demo/Rehearse.html` in Chrome. **Play** follows the script. **Audience view** shows just the video and captions. The silent `IE421-demo.mp4` plays at 2560 × 1440 and 30 frames per second. Follow `START-HERE.txt` to record narration from `Narration.txt` or use `Manuscript.md` for a longer presentation. The [live setup](#live-setup) is optional.

**The result to remember** is 62 additional messages across the two helicopters, from **745 to 807 (+8.3%)**. The video includes both recovery experiments. Its overview shows **+20** for N4174L and **+42** for N145MC. The original dashboard replay covers the first 20 additions across both aircraft.

Practice at **1×**. Read each line at a conversational pace, then wait for the next timestamp. If you prefer to speak from notes, select **Cues only**. Leave a beat for the counter to change at **3:39**. If three people are presenting, switch speakers when the helicopter map appears at **1:50** and when the camera comes back at **3:00**.

## Five-minute script

The headings follow the video clock. **IQ** refers to in-phase and quadrature samples, the two components of the recorded radio signal. Times marked **IQ** are seconds into the December 14 recording. Only the quoted lines are spoken. Read ADS-B, IQ, CRC, SIC and IMM one letter at a time. Say “C plus plus” for C++ and “MAT-lab” for MATLAB.

### 0:00–0:20 · Introduction and the light over Chicago

Begin speaking on the title slide. At 0:04, the title fades and the blue circle appears. Follow the light in the wide skyline view. At 0:08, **N4174L** appears as a possible match. At 0:14, show both reports on the timeline. The gap starts about 12 seconds after the **Both lights** reference frame at IQ 160.720 s.

> We built software to recover flight data.
>
> See that light in the blue circle over Chicago?
>
> We think it’s this helicopter. Its position reports are almost a second apart.
>
> Did it send another one in between?

### 0:20–1:00 · Chicago traffic and probabilistic bit estimation

Start on the [main map](DEMO_EVIDENCE.md#chicago-traffic-on-the-main-map) with the December 9 replay running. Follow the yellow cones. At 0:29.5, switch to **Scheduled collisions** in **IQ Workbench**. Compare the starts at 800,000 and 800,020 microseconds. Click **Run scenario** at 0:33.5 and expand **C++ matches by signal strength** at 0:39. Point to the **Collided** column.

At 0:43, the **Probabilistic bit estimation** graphic shows a [separate decoder test](DEMO_EVIDENCE.md#probabilistic-bit-estimation). Read the blue bar first. At 0:49, the green bar shows what changes when we use the last verified callsign. At 0:56, point to CRC. The cyclic redundancy check tests the proposed repair for errors.

> These planes broadcast their positions using ADS-B. When signals overlap, we can miss an update.
>
> Here we start two transmissions just twenty microseconds apart.
>
> We get six of nine messages from the radio samples, or IQ data. Two overlapped.
>
> What’s the chance this bit is a one? About forty percent.
>
> With the last verified call sign, that jumps to ninety-three percent.
>
> We still check the whole message for errors.

### 1:00–1:25 · Successive interference cancellation (SIC)

Follow the three traces from top to bottom. The orange trace is the signal we reconstructed. The blue trace is what remains. Compare the [Default and SIC rows](core/bench/RECOVERY_COMPARISON.md#truth-scored-test). At 1:17, switch to [RX1 on the December recording](core/bench/RECOVERY_COMPARISON.md#december-14-replay). Leave the gray dots visible.

> With successive interference cancellation, we subtract the signal we’ve decoded and listen again.
>
> In a larger simulation, SIC uncovered 74 more messages. All of them overlapped.
>
> On the recording, other channels backed up just ten of the 122 candidates.

### 1:25–1:50 · Beamforming

Start the **Beamforming lab** on orange Signal A. At 1:35, click **Steer** beside blue **Signal B**. At 1:40, drag **E1** from 75° to −105°. Watch Signal B drop from 0 to −3.5 dB. At 1:47, click **Steer** beside B again.

> For the helicopter we tried beamforming. These six simulated antennas show how we can listen in one direction.
>
> Watch the green curve swing toward the blue signal.
>
> Shift one antenna by half a cycle and we lose three and a half decibels.
>
> Steering lines the signals up again.

### 1:50–2:25 · Kalman and IMM forecasts

In the **Helicopter passes** overview tab, play from IQ 116 s at **8×**. At about IQ 164 s, click **Fit both tracks**. At 2:00, under **Inspect a forecast or extra reply**, choose **N145MC · 91.787 s · 6 s forecast**. Switch from the blue helicopter to the green one for this forecast. Follow the white constant-velocity Kalman forecast, then the dashed purple interacting multiple-model (IMM) forecast. Pause on the green dot.

> Here are both helicopters over Chicago. Orange dots and yellow diamonds mark the messages we recovered.
>
> Let’s pause here. Where will the green helicopter be in six seconds?
>
> The white Kalman forecast assumes steady speed and heading. The purple IMM filter also allows for turns.
>
> The green dot shows the position it reported. White missed by 65 meters, purple by 24.

### 2:25–3:00 · Signal-to-noise ratio (SNR)

Return to the blue helicopter. Click **Fit both tracks**, open **Full pass RF statistics** and find **N4174L**. Point to RX2 first. At 2:43, reveal how many broadcasts came through on RX1 alone. At 2:51, switch to **Reply by IQ time** on the recorded pass. Show **172.561341 s** and then **173.505280 s**.

> Now back to the blue helicopter. We recorded it on two radio channels.
>
> The one with the higher signal-to-noise ratio picked up 453 messages.
>
> The weaker channel caught 44 broadcasts the stronger one missed.
>
> That’s 497 distinct broadcasts.
>
> Here’s the gap we started with. Both channels heard the first position report. Only one heard the second.

### 3:00–3:35 · Matching the camera to the radio

Return to **Both lights** and keep the wide view. At 3:05, point to the 0.573 s offset. At 3:11, show the three aircraft used for alignment. At 3:15, play the [comparison of nine tracks](DEMO_EVIDENCE.md#which-aircraft-best-matched-the-light). The orange marker for the runner-up appears at 3:21. The blue trail for the closest match appears at 3:25. Both distances are medians in the original 4K video. At 3:27, show the effect of shifting the time on the best match.

For a live run, use the presentation video for the comparison overlay. In the standard helicopter replay, set **Recording time** to IQ 160.720 s.

> How sure are we that the light in the video is our helicopter?
>
> First we lined up the two clocks.
>
> Three other aircraft helped us work out the camera angle.
>
> Then we compared nine tracks with the light.
>
> The runner-up missed by 257 pixels.
>
> Blue missed by about five.
>
> Shift the timing by less than a second, and the error jumps to 28 pixels.

### 3:35–4:14 · The missing reply

Point to N4174L and pause at **3:39** as the blue counter goes from **+9 to +10**. The orange ring marks the recovered position report at IQ 173.079 s. The green counter advances from +16 to +26 during the jump from IQ 160.720 s. In the live demo, select **N4174L · 173.079 s · Equal-weight reply** to make the same jump.

At 3:46, open **Reply by IQ time** in the recorded pass and choose **173.079307 s**. Point to **0/2 independent decodes** and the **Beam** row. The phase-aligned sum is the equal-gain combining (EGC) result. At 3:53, show the decoded message. At 4:00, point to **82A** in the video. The live app shows **82A** just after **A4F11058** in the [raw message](DEMO_EVIDENCE.md#one-position-report-at-173079-seconds). At 4:05, return to the original timeline.

> Watch the blue counter. It’s at nine.
>
> Now it’s ten. There’s the report we were looking for.
>
> Neither channel could read it alone. We used five earlier broadcasts to line up the two signals.
>
> Our C++ and MATLAB decoders agreed on all 112 bits.
>
> Those three highlighted digits tell us the pressure altitude. Thirteen hundred feet.
>
> An analyst can now trace that point on the map to the helicopter’s own report.

### 4:14–4:40 · From one helicopter to the full pass

In **View steered results**, point to **Equal weighting** for N4174L. At 4:26, expand **Weighted recoveries by time and payload**. The original test covered 13 of this helicopter’s 44 windows and took the count from 327 to 338. We then used the antenna spacing and orientation estimated on December 9 to steer the beam in previously skipped windows.

Start “That’s 62 more messages” at 4:34. At 4:35, show the [full-pass result](DEMO_EVIDENCE.md#december-14-helicopter-results). For a live run, click **Fit both tracks** in the overview tab. Point to **+20** for N4174L and **+42** for N145MC. The two channels together decoded 745 distinct broadcasts before beamforming. The 62 additions brought the total to 807.

> How often did that work? We first checked thirteen intervals on the blue track.
>
> With equal weights we found eight more messages. Changing the weights brought us to eleven.
>
> Then we used antenna geometry to check gaps on both tracks.
>
> That’s 62 more messages, up 8.3%.

### 4:40–5:00 · What the second channel picked up

At 4:40, return to Chicago for the [December 9 coverage comparison](DEMO_EVIDENCE.md#the-december-9-replay). The bars compare one channel with the distinct broadcasts heard by either channel over 43 minutes and 24 seconds. The green segment shows the 127,890 broadcasts that only the second channel picked up. The map plays a short excerpt from the start of the study.

At 4:50, the closing slide shows the [project on GitHub](https://github.com/ryan-air/IE421-G19-ADSB). Finish the comparison as the map fades. Leave the entire closing slide silent from 4:50 to 5:00.

> In another recording over Chicago, the second channel caught nearly 128,000 broadcasts the first missed.

## Live setup

If the services aren’t running, follow [flight map setup](bench/group05/README.md#launch). Run `./start.sh` from the repository root to start the dashboard, gateway and Workbench together. Use `./stop.sh` when finished. Keep raw recordings and the receiver location private.

| Tab | Prepare before starting the timer |
|---|---|
| 1 · [Camera](bench/coherent/SKYLINE.md#try-the-pass) | Use the presentation video for the camera overlay. To check the original MP4 separately, pause it near 160.147 s. The standard dashboard shows the radio replay only. |
| 2 · [Main map](http://127.0.0.1:8001/) | Open **Replay and labs → Import recording** and load the prepared December 9 replay beginning at 08:37:52. Pause near 1:07 at **1×** over Chicago. Collapse the panels. If you don’t have the recording, play the demo video from 0:20. |
| 3 · [Workbench](http://127.0.0.1:8765/) | **C++ generator → Scheduled collisions**. Run once before presenting and check for 6 of 9 messages. Expand **C++ matches by signal strength**. Switch to the video at 0:43 for the bit estimates. |
| 4 · [SIC results](core/bench/RECOVERY_COMPARISON.md) | Use the Markdown preview at **Truth-scored test** or the video at 1:00. Default recovered 277 overlaps and SIC recovered 351. |
| 5 · [Beamforming lab](http://127.0.0.1:8001/beamforming/beamforming.html) | **Reset lab**. Show the polar plot, both **Steer** buttons and the **E1** phase slider. This illustrates six simulated elements. The helicopter data uses two channels. |
| 6 · [Overview](http://127.0.0.1:8001/?demo=helicopters) | Set **8×**, move to IQ 116 s and pause. After the short replay, click **Fit both tracks** before choosing the forecast so the later fix is visible. |
| 7 · [Recorded pass](http://127.0.0.1:8001/beamforming/recorded.html?recording=dec14-helicopters&track=A4F110) | Select **View steered results**. Under **Reply by IQ time**, start at **172.561341 s**. Show **173.505280 s** next, then return at 3:46 to select **173.079307 s**. Keep **Weighted recoveries by time and payload** collapsed until 4:26. |

In the overview, choose **N4174L · 173.079 s · Equal-weight reply**. Point to the timestamp and payload, then show **0/2 independent decodes** in the recorded pass.

## Questions after the demo

**What could someone use this for?** A flight analyst could reopen a recording, check a gap and trace a recovered report to its timestamp and bits. This was an offline replay. A field trial would need fresh flights and measurements of processing time and false detections.

**What would a live test measure?** Timestamp each incoming radio sample and the first map update that uses it. Compare delays for ordinary and recovered reports, including the slowest 1%. Use an independent receiver to check the additional reports and count any that remain unverified. The demo uses recordings.

**How do the two percentage gains differ?** On December 14, beamforming added **8.3%** to the distinct broadcasts the C++ decoder had already read on either channel across both helicopter tracks. On December 9, using both channels picked up **26.5%** more broadcasts than the first channel alone. Each percentage has its own recording and baseline.

**Why does the earlier callsign help?** Aircraft often repeat their callsign. If the radio signal is ambiguous, we can use a recently verified copy to estimate what the aircraft sent. In the [decoder test](DEMO_EVIDENCE.md#probabilistic-bit-estimation), the earlier copy had a one in the same spot. The estimate for that bit goes from 40% to 93%. The decoder uses the estimate to decide which repairs to try first. It still checks the message’s CRC and aircraft address.

**Did you also test whether repairs could hide a good message?** Yes. In a separate decoder check, nine messages went missing. The decoder corrected a weak bit in the first message. When it started looking again, it had already passed the start of the second. We extended the overlap check from 16 to 32 microseconds after a weak-bit repair. During that extra search, we accept only messages that pass the full cyclic redundancy check (CRC). All nine returned at their original timestamps.

**What does 806,828 mean?** We turned repair off and counted the ADS-B messages in downlink format 17 (DF17) that each channel decoded cleanly. With the fix, repair kept all 806,828 of those decodes. Counting a broadcast heard by both channels just once gives 610,361 distinct transmissions. [This test](DEMO_EVIDENCE.md#the-december-9-replay) tells us whether we kept what we could already read. We don’t know how many transmissions both channels missed.

**Can the map use data from another system?** Yes. The [PostgreSQL option](bench/group05/POSTGRES.md) reads positions from batches that Group 24 has committed. The map shows each aircraft’s latest fix and how recent the data is. The helicopter demo uses a recorded replay. Database updates depend on when each batch arrives.

**How did you get 8.3%?** Across IQ seconds 24–288, the two channels picked up 745 distinct messages. N4174L went from 497 to 517 and N145MC from 248 to 290. That gives 807 in all. Dividing the 62 additional messages by 745 gives 8.3%. The 44 heard only by RX1 on the blue track already count toward the 745.

**Why does the recorded pass show smaller numbers?** The first test had enough prior phase measurements for 19 of 88 six-second windows across the two tracks. It added 20 messages. Using the antenna geometry from December 9 let us recover another 42 in previously skipped windows. The [map totals](DEMO_EVIDENCE.md#december-14-helicopter-results) include both tests.

**Did steering alone recover that message?** Adding signal magnitudes also recovered the 173.079 s report. The example shows equal-gain combining (EGC), which scales each channel by its noise level, aligns their phases and adds them with equal weights.

**How did you check the 62 messages?** MATLAB decoded all 62 on the same combined samples. One of the original 20 also decoded on RX2 in MATLAB. The later test excluded any such matches. Applying that stricter check to both tests gives 61 additions. The demo counts the 62 messages added to the original C++ baseline.

**What did the aircraft actually send?** At 173.079307 s it broadcast a position message with 1,300 ft of pressure altitude. Pressure altitude measures height relative to a standard atmospheric pressure reference. Street clearance depends on local conditions and terrain. The app interpolates the map marker. The [message audit](DEMO_EVIDENCE.md) shows how the report splits 944 ms into 518 and 426 ms.

**Was the signal always stronger?** No. Across 226 matched N4174L observations, the median gain for an equal mix relative to the stronger channel was −1.5 dB. For the example at 173.079 s the estimated signal-to-noise ratios were 24.9 dB on RX1, 32.4 on RX2 and 32.8 on the combined signal.

**How certain is the light’s identity?** N4174L was the closest of nine eligible tracks in this clip. We estimated the camera view using three other aircraft. The median distance to the light was 5.33 pixels for N4174L over 104 frames and 257.35 pixels for the runner-up over 95 frames. We’d need an independent identification to be certain.

**Why did the error jump to 28 pixels?** We used the same clock alignment to compare all nine aircraft. Then we shifted N4174L’s track by 0.789 seconds. Its median distance from the light went from 5.33 to 28.21 pixels. The camera checks the path. The radio supplies the message bits.

**How does SIC differ from beamforming?** Successive interference cancellation (SIC) subtracts a reconstructed signal so the decoder can look for overlapping replies. Beamforming combines signals from different antennas. The 74 extra replies came from the SIC simulation. The 62 extra helicopter messages came from combining two recorded channels.

**What made the purple forecast different?** The white Kalman forecast assumes constant velocity. The interacting multiple-model (IMM) filter adjusts the weights it gives to straight flight, left and right turns, and acceleration as new reports arrive. The distances shown are errors on one turn.

## Credits and sources

The QR code links to the [project repository](https://github.com/ryan-air/IE421-G19-ADSB).

The IE 421 Group 09 team at the University of Illinois Urbana-Champaign added the radio measurements and replay tools to the [original flight map by Group 05](bench/group05/README.md). Map imagery comes from Esri and its contributors.

[Workbench reference](bench/iq-gui/USER_GUIDE.md#first-experiment) · [Same-sample comparison](core/bench/RECOVERY_COMPARISON.md) · [Scored windows](bench/coherent/DEC14.md#helicopter-replay-results) · [Camera timing and checks](bench/coherent/SKYLINE.md) · [Pass measurements](bench/group05/README.md#full-pass-rf-statistics) · [December 9 decoder test](bench/coherent/DEC09_BATCH.md#why-bounded-repair-skipped-nine-clean-replies)
