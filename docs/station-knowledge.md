What the station's sensors can and cannot do (physics only; no thresholds).
Temperature and pressure: the real processes (seasonal shift, weather fronts) take hours, so a jump or a flat line in either is never a real event; it is a sensor fault or a late-data artefact.
Wind: a real gust rises over several seconds and stays up or falls back gradually. A single one-second excursion that returns at once is a spike fault.
Vibration: the sensor sits on the pedestal of a scanning radar. A real event is the drive speeding up or slowing down: the level changes and stays changed for tens of seconds. A one-second excursion, or a level that drops and stays down, is a fault.
Solar: a real event is a cloud edge, a change of tens of seconds that holds. A one-second excursion is a spike fault.
A flat line on any stream is a stuck sensor, a fault.
A step or drift fault offsets the reading and holds it without a natural shape.
When late data arrive out of order after an outage, the replay can look like an event; that is a backfill artefact, whatever the numbers.
