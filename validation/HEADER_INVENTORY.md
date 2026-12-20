# Direct parity check for possible DF17 header damage

Run with Python 3.12 and pyModeS 3.7.0 on recordings you are authorized to analyze.

    python3 -m pip install pyModeS==3.7.0
    python3 -B -m unittest discover -s validation -p test_header_inventory.py
    python3 -B validation/header_inventory.py input.adsbrec

Each JSON line corresponds to one input in argument order. The shared recording reader checks container integrity. Count unflagged 14-byte records differing from DF17 by one format bit. For the diagnostic only, test parity after substituting DF17 without changing any other bits. No file is rewritten or candidate forwarded. Report candidate type codes and counts with prior unflagged zero-remainder DF17 evidence for the putative aircraft or the original syndrome within 60 seconds inclusive. Unobserved counter keys mean zero. A recent aircraft does not prove a given transmission came from that aircraft.

The retained 74187-record synthetic fixture (SHA-256 9262a1bd92fdd651f93e7fb51bcd409d1cdd1efa3c808951e0bc17a11733564b) yielded six candidates, two each under apparent DF1, DF16 and DF21. All six had prior direct evidence. Two were airborne position messages. Real acquisition may suppress long frames bearing a short-format header. No candidates were found among 14080 screened replies on the 1414259-record November comparison input. This is a screening result on retained messages. No false-positive rate or repair recommendation follows. Codex assisted with development and testing.
