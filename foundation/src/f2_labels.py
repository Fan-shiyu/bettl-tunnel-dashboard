"""F2-08 label proposals: English labels, short labels and one-sentence explanations for codes.

Every translation here is a proposal by the producer (source = proposal) unless the text
comes straight from the dictionary workbook (source = dictionary). Dutch terms are
translated literally where possible; railway terms get a plain explanation.
"""
from __future__ import annotations

import re

from f1_patch import CLASS_LABEL

SYSTEMS = {
    'BI': ('Availability indicator', 'Shows per tube and platform whether the tunnel is safe to use and which repair warning (IW or OAW) applies.'),
    'BUISMODE': ('Tube operating mode', 'Operating mode of a tube or the platform: normal operation, maintenance or emergency.'),
    'CSA': ('Train detection', 'Detects trains in the tunnel: train detectors, standstill detection sections, track sections, signals and running direction.'),
    'CTA': ('Linear heat detection', 'Heat-sensing cables along the tubes that detect fire by temperature, read out by detector units.'),
    'CUA': ('Weather sensors', 'Weather station in the tunnel and at ground level: wind direction, wind speed, temperature and humidity.'),
    'EFB': ('Electrical protection', 'Protection signals of the 400 V and 690 V distribution and the battery backup supplies.'),
    'EHA': ('Fire alarms', 'Fire alarm installation: automatic detectors, manual call points and the fire alarm panel.'),
    'EKB': ('690 volt distribution', 'Main 690 V power distribution that feeds the tunnel fans, with switches, mains monitors and energy meters.'),
    'EKC': ('400 volt distribution and station lighting', 'Main 400 V power distribution and the lighting of the station, platforms and grounds.'),
    'EKE': ('Tunnel and service-room lighting', 'Lighting in the tubes, stairwells and technical rooms, plus battery-backed power monitoring.'),
    'EUE': ('Battery-backed power (UPS)', 'Uninterruptible power supplies A and B that keep safety systems running when mains power fails.'),
    'EWC': ('Radio communications', 'Radio installation for emergency services in the tunnel.'),
    'EWD': ('Telephone exchange', 'Telephone exchange of the tunnel.'),
    'EWF': ('Cameras', 'Closed-circuit camera system of the tunnel.'),
    'EWG': ('Control network switches', 'Network switches of the tunnel control system.'),
    'JLA': ('Tunnel ventilation', 'Tunnel ventilation: one system per tube with 16 large jet fans that push smoke out in a fire.'),
    'JLB': ('Smoke exhaust and pressurisation', 'Smoke and heat exhaust of the station and overpressure fans that keep stairwells smoke-free.'),
    'JPA': ('Drainage', 'Drainage: pump cellars with pumps and water level measurements that remove water from the tunnel.'),
    'KETENTEST': ('Control-chain tests', 'Tests of the complete control chain of the tunnel control computers.'),
    'OA': ('Operator alarm timers', 'Timers used to verify and escalate alarms that the operator must handle.'),
    'PHZ': ('Escape route signs', 'Illuminated signs that show the way to the nearest emergency exit.'),
    'PJA': ('Public address and evacuation', 'Loudspeaker system for announcements and evacuation messages.'),
    'PZA': ('Intercom', 'Intercom system; only its fault signal is in the data.'),
    'SCA': ('Escape doors and access', 'Escape doors with locks, other doors and access points, contour lighting and warning signals.'),
    'SGA': ('Fire main', 'Fire-fighting water main with fire pumps, valves and pressure measurements.'),
    'SMC': ('Lifts', 'Lifts 1 to 3 at the platforms.'),
    'XZK': ('Energy management', 'Energy manager that coordinates power use.'),
    'ZAB': ('Tunnel control computers', 'PLCs (industrial control computers) and their remote input/output units.'),
    'ZHC': ('Automatic test planning', 'Planning of the automatic periodic tests of tunnel installations.'),
    'ZKA': ('Control server cabinet', 'Server cabinet of the tunnel control installation.'),
}
CLASS_EXPLANATION = {
    'physical_fan': 'One of the 16 large jet fans in a tube that move air and smoke along the tunnel.',
    'ventilation_system': 'The ventilation system of one tube, which controls its 16 jet fans.',
    'drainage_pump': 'A pump in a pump cellar that removes water from the tunnel.',
    'availability_indicator': 'Indicator that shows whether a tube or the platform may be used and which repair warning applies.',
    'train_standstill_detection': 'Detection of a train standing still in a tunnel section, which can trigger safety measures.',
    'track_section': 'A stretch of track used to detect whether a train occupies it.',
    'railway_signal': 'A trackside signal that tells train drivers whether they may proceed.',
    'running_direction': 'The direction in which trains run on a track.',
    'train_detector': 'A sensor that detects a passing train.',
    'public_address': 'Loudspeaker system for announcements and evacuation messages.',
    'fire_pump': 'A pump that pressurises the fire-fighting water main.',
    'fire_main_system': 'The fire-fighting water main as a whole.',
    'fire_main_valve': 'A valve in the fire-fighting water main, operated by hand or by motor.',
    'fire_main_pressure_sensor': 'A pressure gauge on the fire-fighting water main.',
    'smoke_hatch': 'A roof hatch in the station that opens to let smoke and heat escape.',
    'smoke_exhaust_system': 'The smoke and heat exhaust system of the station building.',
    'overpressure_ventilation': 'Fans that keep a stairwell at higher air pressure so smoke stays out.',
    'fire_alarm_panel': 'The central panel that collects all fire alarms.',
    'manual_call_point': 'A button people press to raise a fire alarm by hand.',
    'fire_detector': 'An automatic detector that senses fire or smoke.',
    'heat_detector': 'A section of heat-sensing cable that detects fire by temperature.',
    'heat_detector_unit': 'The unit that reads out a heat-sensing cable.',
    'lighting_system': 'The control system of the tunnel or platform lighting.',
    'lighting_group': 'A group of lights that is switched together.',
    'escape_door': 'A door or locked escape door that gives access or a way out.',
    'lift': 'A passenger lift at the platforms.',
    'ups': 'An uninterruptible power supply that keeps systems running on batteries when mains power fails.',
    'energy_monitor': 'A meter that measures voltage, current and power on a power feeder.',
    'energy_manager': 'The system that coordinates energy use.',
    'mains_monitor': 'A relay that monitors whether mains voltage is present.',
    'arc_flash_detector': 'A sensor that detects electrical arcs in switchgear.',
    'voltage_presence': 'A signal that tells whether voltage is present on a supply.',
    'switchgear': 'Electrical switches and breakers that connect or disconnect power feeders.',
    'electrical_protection': 'A protection device signal in the power distribution.',
    'weather_sensor': 'A sensor for wind, temperature or humidity.',
    'water_level_sensor': 'A switch or gauge that measures the water level in a pump cellar or on the track.',
    'drainage_cellar': 'A pump cellar that collects water from the tunnel.',
    'escape_route_sign': 'An illuminated sign that points to the nearest emergency exit.',
    'warning_signal': 'A warning light or sign for people in the tunnel.',
    'network_switch': 'A network switch of the tunnel control network.',
    'control_computer': 'A tunnel control computer (PLC), remote input/output unit or server cabinet.',
    'tube_mode': 'The operating mode of a tube or the platform.',
    'operator_alarm': 'A timer used to verify and escalate operator alarms.',
    'test_planning': 'Planning entry for automatic periodic tests.',
    'communication': 'Radio, telephone, camera or intercom system.',
    'other': 'An object that matches none of the class rules.',
}
QUANTITIES = {
    'Aantal foutieve detectie': ('False detections count', 'False detections', 'Number of false detections reported by a train detector in the minute.'),
    'Batterij capaciteit': ('Battery runtime remaining', 'Battery runtime', 'Remaining battery runtime of a UPS in minutes.'),
    'Batterij capaciteit %': ('Battery charge', 'Battery charge', 'State of charge of a UPS battery in percent.'),
    'Blind vermogen (kVAR)': ('Reactive power', 'Reactive power', 'Reactive power on an electrical feeder; it can be negative.'),
    'Cosinus Phi': ('Power factor (cos phi)', 'Power factor', 'Ratio of real to apparent power, between -1 and 1; the reported unit Grd is kept as delivered.'),
    'Frequentie (Hz)': ('Frequency', 'Frequency', 'Mains frequency in hertz, about 50 when energised and 0 when the feeder is off.'),
    'Geen detectie': ('Missed detections count', 'Missed detections', 'Number of times a train detector expected a train but detected none.'),
    'Inschakelduur per start': ('Run time per start', 'Run time per start', 'How long a pump ran after its last start, in minutes.'),
    'Luchtvochtigheid': ('Relative humidity', 'Humidity', 'Relative humidity of the air in percent.'),
    'Meetwaarde': ('Pressure', 'Pressure', 'Water pressure in the fire main in bar.'),
    'Motorstroom': ('Motor current', 'Motor current', 'Electrical current drawn by a motor; near zero when the motor is off.'),
    'Schijnbaar verm. (kVA)': ('Apparent power', 'Apparent power', 'Apparent power on an electrical feeder in kVA.'),
    'Snelheid': ('Speed', 'Speed', 'Speed reported by a fire pump drive; the unit is not given.'),
    'Spanning fase L1': ('Voltage phase L1', 'Voltage L1', 'Voltage on phase L1 of a three-phase feeder.'),
    'Spanning fase L2': ('Voltage phase L2', 'Voltage L2', 'Voltage on phase L2 of a three-phase feeder.'),
    'Spanning fase L3': ('Voltage phase L3', 'Voltage L3', 'Voltage on phase L3 of a three-phase feeder.'),
    'Stroom fase L1': ('Current phase L1', 'Current L1', 'Current on phase L1 of a three-phase feeder.'),
    'Stroom fase L2': ('Current phase L2', 'Current L2', 'Current on phase L2 of a three-phase feeder.'),
    'Stroom fase L3': ('Current phase L3', 'Current L3', 'Current on phase L3 of a three-phase feeder.'),
    'TSD sectie bezettijd': ('Section occupancy time', 'Occupancy time', 'How long a train standstill detection section has been occupied, in seconds.'),
    'Temperatuur': ('Temperature', 'Temperature', 'Temperature in degrees Celsius.'),
    'Timer (min)': ('Timer, minutes part', 'Timer minutes', 'Minutes part of an availability indicator countdown timer.'),
    'Timer (sec)': ('Timer, seconds part', 'Timer seconds', 'Seconds part of an availability indicator countdown timer.'),
    'Timer (uren)': ('Timer, hours part', 'Timer hours', 'Hours part of an availability indicator countdown timer.'),
    'Verificatie Timer': ('Verification timer', 'Verification timer', 'Time the operator has to verify an alarm, in seconds.'),
    'Vermogen': ('Active power', 'Active power', 'Real power on an electrical feeder in kW; it can be negative.'),
    'Windrichting': ('Wind direction', 'Wind direction', 'Wind direction in degrees.'),
    'Windsnelheid': ('Wind speed', 'Wind speed', 'Wind speed; reported unit mm/s is kept although values look like m/s.'),
}
UNITS = {
    '[-]': ('No unit (count)', 'count', 'A count or index without a physical unit.'),
    'min': ('Minutes', 'min', 'Time in minutes.'), 'sec': ('Seconds', 's', 'Time in seconds.'), 'h': ('Hours', 'h', 'Time in hours.'),
    '%': ('Percent', '%', 'Percentage from 0 to 100.'), 'kvar': ('Kilovolt-ampere reactive', 'kvar', 'Unit of reactive power.'),
    'Grd': ('Degrees (reported unit)', 'deg', 'Degrees as reported; for cos phi the true quantity has no unit.'),
    'Hz': ('Hertz', 'Hz', 'Cycles per second, unit of frequency.'), 'bar': ('Bar', 'bar', 'Unit of pressure; 1 bar is about atmospheric pressure.'),
    'A': ('Ampere', 'A', 'Unit of electrical current.'), 'kVA': ('Kilovolt-ampere', 'kVA', 'Unit of apparent power.'),
    'V': ('Volt', 'V', 'Unit of voltage.'), 'grd C': ('Degrees Celsius', 'deg C', 'Unit of temperature.'),
    'kW': ('Kilowatt', 'kW', 'Unit of real power.'), 'mm/s': ('Millimetres per second (reported)', 'mm/s', 'Reported unit of wind speed; the values look like metres per second.'),
}
FAMILY = {
    'pump_running': ('Pump running', 'A drainage pump was switched on (from its In state until it stops).'),
    'fan_running': ('Fan running', 'A tunnel jet fan was running clockwise or anticlockwise.'),
    'component_unavailable': ('Component unavailable', 'The object reported Niet beschikbaar: it could not be used.'),
    'storing': ('Fault', 'A fault-class (Storing) message was active on the object.'),
    'indicator_level': ('Availability indicator level', 'The availability indicator was at a warning level (IW, expired or OAW) or the normal No action level.'),
    'other_state': ('Other state', 'Any other paired comes and goes state message.'),
}
WINDOW = {
    'test_history_only': ('Test history only', 'Days before 1 June 2026 that appear only in the test history.'),
    'pre_commissioning_partial': ('Partial first day', 'The first, partial logbook day, 1 June 2026.'),
    'commissioning': ('Commissioning', 'Commissioning week from 2 to 7 June 2026, before normal operation.'),
    'operational': ('Operational', 'Normal operation from 8 June 2026 onwards.'),
}
WINDOW_TYPE = {
    'test_run': ('Fan test run', 'Minute data around an October automatic fan test, from 10 minutes before to 10 minutes after the result.'),
    'incident': ('Warning incident', 'Minute data around an operational warning incident, for the top 3 candidate driver objects.'),
    'outage_15jul': ('Power loss 15 July', 'Minute data from the 15 July mains power loss for energy, UPS, fire main and ventilation signals.'),
    'fan_run': ('Fan run', 'Minute data around a sampled fan running episode.'),
}
KLASSE = {
    'niet actief': 'Not active', 'Mislukte Q': 'Failed acknowledgement', 'Systeem': 'System', 'Niet actueel': 'Not current',
    'Testhistorie': 'Test history', 'Bedienaar': 'Operator', 'actief': 'Active', 'Comm. Fout': 'Communication fault',
    'Comm. fout': 'Communication fault', 'Schakelproc.': 'Switching procedure', 'Silent': 'Silent', 'Storing': 'Fault',
    'te groot/kl.': 'Too large or too small', 'Ongeldig': 'Invalid', 'Terugmelding': 'Feedback', 'Toekennen': 'Assign',
    '': 'Empty', 'onvolledig': 'Incomplete', 'Manueel': 'Manual', 'Commando': 'Command', 'info': 'Information',
    'meld blokk.': 'Message blocking', 'Kwiteren': 'Acknowledge', 'Verv. waarde': 'Substitute value'}
KLASSE_EXPLAIN = {
    'actief': 'The message reports a state that is active.', 'Storing': 'The message is a fault (Storing) message.',
    'Commando': 'The message is a command sent to the object.', 'Terugmelding': 'The message is feedback from the object confirming a command.',
    'Kwiteren': 'An operator acknowledged the message.', 'Testhistorie': 'The row comes from the automatic test history.'}
RICHTING = {
    'tekst': ('Text', 'A one-off text message without a start or end.'), 'Komt': ('Comes (system format)', 'Start of a state, written in the capitalised system format.'),
    'Gaat': ('Goes (system format)', 'End of a state, written in the capitalised system format.'),
    'komt': ('Comes (PLC format)', 'Start of a state, written in the lowercase format of the PLC (control computer).'),
    'gaat': ('Goes (PLC format)', 'End of a state, written in the lowercase PLC format.'), 'Comm.': ('Communication', 'A communication message.'),
    '': ('Empty', 'No direction given.'), 'Einde': ('End', 'End of an action.'), 'afgebroken': ('Aborted', 'A switching action was aborted.'),
    'in': ('In', 'Switched in.'), 'aanbrengen': ('Apply', 'A blocking or setting was applied.'), 'Aanbrengen': ('Apply', 'A blocking or setting was applied.'),
    'On': ('On', 'Switched on.'), 'Off': ('Off', 'Switched off.'), 'Wissen': ('Clear', 'A blocking or setting was cleared.'),
    'uit': ('Out', 'Switched out.'), 'gestoord': ('Disturbed', 'The object reports a disturbance.'), 'verwijderen': ('Remove', 'A blocking or setting was removed.'),
    'actief': ('Active', 'The state is active.'), 'o.k.': ('OK', 'The object reports it is OK.'), 'Start': ('Start', 'Start of an action.')}
ZONES = {
    'Buis-1W': 'Tube 1 (west)', 'Buis-2O': 'Tube 2 (east)', 'Perron': 'Platform (whole)', 'Perron 1': 'Platform 1', 'Perr.2/3': 'Platform 2/3',
    'Perron 4': 'Platform 4', 'Station': 'Station building', 'Rijwiel': 'Bicycle shed technical rooms', 'Tunnel': 'Tunnel-wide',
    'PK-N': 'North pump cellar', 'PK-Z': 'South pump cellar'}
BUILDING = {
    'T.00': 'Tunnel-wide', 'T.01': 'Platform 1', 'T.02': 'Platform 2/3', 'T.03': 'Platform 4 (called Perron 3 in the dictionary)',
    'T.10': 'Tube 1 (west)', 'T.11': 'Tube 1 track AB', 'T.12': 'Tube 1 track BB', 'T.20': 'Tube 2 (east)', 'T.21': 'Tube 2 track CB',
    'T.22': 'Tube 2 track DB', 'T.81': 'North pump cellar and exits (stairwell 7)', 'T.91': 'Station building', 'T.92': 'Bicycle shed technical rooms',
    'T.93': 'Technical room 1', 'T.94': 'Technical room 2', 'T.95': 'Technical room 3 and south pump cellar', 'T.96': 'Emergency exit 5 and room TR-S3',
    'T.97': 'Emergency exit 2', 'T.98': 'Emergency exit 3', 'T.99': 'Emergency exit 4'}

MELDING_PATTERNS = [
    (r'^Alarm Grp (\d+)$', 'Alarm group {0}', 'Fire alarm from detector group {0}.'),
    (r'^Pre-Alarm Grp (\d+)$', 'Pre-alarm group {0}', 'Early fire warning from detector group {0}, before a full alarm.'),
    (r'^Storing Grp (\d+)$', 'Fault group {0}', 'Fault in fire detector group {0}.'),
    (r'^Uitgeschakeld Grp (\d+)$', 'Switched off group {0}', 'Fire detector group {0} is switched off.'),
    (r'^Testmode actief Grp (\d+)$', 'Test mode group {0}', 'Fire detector group {0} is in test mode.'),
    (r'^Insttest mode\s+Grp (\d+)$', 'Install test mode group {0}', 'Fire detector group {0} is in installation test mode.'),
    (r'^Renovatie mode Grp (\d+)$', 'Renovation mode group {0}', 'Fire detector group {0} is in renovation mode.'),
    (r'^Sturing Zone (\d+)$', 'Control zone {0}', 'Public address control of loudspeaker zone {0}.'),
    (r'^Voeding 24v sel(\d)ch(\d)$', '24 V supply module {0} channel {1}', '24 volt power supply of selection module {0}, channel {1}.'),
    (r'^Sel\.Mod\.(\d) diag Fout$', 'Selection module {0} diagnostic fault', 'Diagnostic fault in selection module {0}.'),
    (r'^Storing Moot (\d+)$', 'Fault in segment {0}', 'Fault in tunnel segment {0}.'),
    (r'^Storing kast (\d+)$', 'Cabinet {0} fault', 'Fault in electrical cabinet {0}.'),
    (r'^Aankomst (\d+)$', 'Arrival {0}', 'Arrival signal {0}.'),
    (r'^Voeding in (\d) 230V uit$', 'Power input {0} 230 V off', 'The 230 volt power input {0} is off.'),
    (r'^(\d+) OPC$', 'Train number', 'A train number reported by train detection; routine traffic, not a fault.'),
]
MELDING = {
    'Aangesproken': 'Triggered', 'Aantal inschakelingen': 'Number of starts', 'Aantal stand Hoog': 'Starts at high setting',
    'Aantal stand Laag': 'Starts at low setting', 'Aantal stand Maximaal': 'Starts at maximum setting', 'Aantal ventilatoren NB': 'Number of fans unavailable',
    'Accent en contour in': 'Accent and contour lighting on', 'Accent en contour uit': 'Accent and contour lighting off', 'Accuduur < 5 minuten': 'Battery time below 5 minutes',
    'Afvoer blokkeren': 'Block drainage', 'Afvoer vrijgeven': 'Release drainage', 'Afwijzen': 'Reject', 'Alarm': 'Alarm', 'Alarm actief': 'Alarm active',
    'Alarmeren knop bediend': 'Alarm button pressed', 'Automatisch bedrijf': 'Automatic mode', 'Automatische test in': 'Automatic test on',
    'Automatische test uit': 'Automatic test off', 'Beperkt beschikbaar': 'Limited availability', 'Bewakingstijd tss': 'Standstill monitoring time',
    'Blokkade actief': 'Blocking active', 'Blokkade niet actief': 'Blocking inactive', 'Blokkeren': 'Block', 'Blusgereed': 'Ready to extinguish',
    'Brandmelding': 'Fire alarm', 'Brandmelding voormelding': 'Fire pre-alarm', 'Calamiteit mld naar BEV': 'Emergency report to operator',
    'Calamiteit ontvangen': 'Emergency received', 'Communicatie fout': 'Communication error', 'Communicatie met eindh': 'Communication with end device',
    'Communicatie storing': 'Communication fault', 'Data treinnr. verouderd': 'Train number data outdated', 'Dicht': 'Closed',
    'Direct herstel < 36 uur': 'Repair within 36 hours (IW)', 'Doormeld. Alarm Centrale': 'Alarm forwarded to control centre', 'Escalatietijd': 'Escalation time',
    'Externe fout': 'External fault', 'Foutieve det. storing': 'False detection fault', 'Foutieve detectie (R)': 'False detection',
    'Gaat naar open/dicht': 'Moving to open or closed', 'Geen actie': 'No action (normal)', 'Geen detectie storing': 'No-detection fault',
    'Geen detectie(2)': 'No detection (2)', 'Geen rijweg ingesteld': 'No route set', 'Geleverd (kWh)': 'Energy delivered (kWh)',
    'Geleverd complex (kWH)': 'Energy delivered, complex (kWh)', 'Geleverd station (kWH)': 'Energy delivered, station (kWh)', 'Gesloten': 'Closed',
    'Handmatig bedrijf': 'Manual mode', 'Handmatige bypass in': 'Manual bypass on', 'Hardware storing': 'Hardware fault',
    'Her-activeringstijd tss': 'Standstill reactivation time', 'Herstelperiode verlopen': 'Repair period expired', 'Hoge druk': 'High pressure',
    'Hoofdschakelaar a': 'Main switch A', 'Hoofdschakelaar b': 'Main switch B', 'Hysterese rookluiken': 'Smoke hatch hysteresis', 'Hysteresis': 'Hysteresis',
    'In': 'On', 'In 100 procent': 'On at 100 percent', 'In 50 procent': 'On at 50 percent', 'In groep A': 'On, group A', 'In groep B': 'On, group B',
    'In hoog': 'On, high', 'In laag': 'On, low', 'Ingeschakeld Linksom': 'Running anticlockwise', 'Ingeschakeld Rechtsom': 'Running clockwise',
    'Ingeschakeld stand Hoog': 'Running at high setting', 'Ingeschakeld stand Laag': 'Running at low setting', 'Ingeschakeld stand Max': 'Running at maximum setting',
    'Insch. laatste actief': 'Last start active', 'Insch. laatste niet act': 'Last start not active', 'Interne fout': 'Internal fault',
    'Kast 230V uit niet insch': 'Cabinet 230 V off, cannot start', 'Ketentest in': 'Chain test on', 'Ketentest uit': 'Chain test off', 'Legen': 'Emptying',
    'Lokaal bedrijf': 'Local mode', 'Looptijdfout dicht': 'Travel time fault closing', 'Looptijdfout dicht (R)': 'Travel time fault closing',
    'Looptijdfout open': 'Travel time fault opening', 'Looptijdfout open (R)': 'Travel time fault opening', 'Max afname bereikt': 'Maximum consumption reached',
    'Max. inschakelduur (R)': 'Maximum run time', 'Maximale inschakelduur': 'Maximum run time', 'Mode Bedrijf': 'Mode: operation',
    'Mode Calamiteit': 'Mode: emergency', 'Mode Onderhoud': 'Mode: maintenance', 'Mode Onderhoud (T)': 'Mode: maintenance (T)', 'Mode Vluchten': 'Mode: evacuation',
    'Module 8 diag: Fout': 'Module 8 diagnostic fault', 'Motorstroom nominaal': 'Motor current nominal', 'Motorstroom te laag': 'Motor current too low',
    'NB_C1': 'Not available C1', 'Netvoeding uitval': 'Mains supply failure', 'Netwerkfout': 'Network fault', 'Niet Beschikbaar': 'Not available',
    'Niet beschikbaar': 'Not available', 'Normaal bedrijf': 'Normal operation', 'Normale druk': 'Normal pressure', 'Omschakeling actief': 'Changeover active',
    'Omschakeling niet actief': 'Changeover inactive', 'Omschakeltijd A+B min': 'Changeover time A+B (minutes)', 'Omschakeltijd A+B uur': 'Changeover time A+B (hours)',
    'Onderdrukken': 'Suppress', 'Onderdrukkingstijd': 'Suppression time', 'Ontr.bericht actief': 'Evacuation message active',
    'Ontr.bericht niet actief': 'Evacuation message inactive', 'Onvold. Vent. Beschik.': 'Insufficient ventilation available', 'Open': 'Open',
    'Open (bedrijf)': 'Open (operation)', 'Openingstijd minuut': 'Opening time (minute)', 'Openingstijd uur': 'Opening time (hour)', 'Paraat': 'Ready',
    'Regenmelder': 'Rain detector', 'Reguliere rijweg Links': 'Regular route left', 'Reguliere rijweg Rechts': 'Regular route right', 'Reset': 'Reset',
    'Sectie bezet': 'Section occupied', 'Sectie niet bezet': 'Section free', 'Sectiestoring': 'Section fault', 'Sein Rood': 'Signal red',
    'Sein niet rood': 'Signal not red', 'Sluiten tunnelbuis': 'Close tunnel tube (OAW)', 'Sluitingstijd minuut': 'Closing time (minute)',
    'Sluitingstijd uur': 'Closing time (hour)', 'Staffeltijd inschakelen': 'Staggered switch-on time', 'Staffeltijd uitschakelen': 'Staggered switch-off time',
    'Standfout': 'Position fault', 'Standfout (R)': 'Position fault', 'Statische bypass': 'Static bypass', 'Storing': 'Fault', 'Storing 24 V': 'Fault 24 V supply',
    'Storing accu': 'Battery fault', 'Storing beveiligng PDU A': 'Protection fault PDU A', 'Storing beveiligng PDU B': 'Protection fault PDU B',
    'Storing cal mld naar BEV': 'Fault in emergency report', 'Storing luchtrichting': 'Air direction sensor fault', 'Storing luchtsnelheid': 'Air speed sensor fault',
    'Storing luchtvochtigheid': 'Humidity sensor fault', 'Storing temperatuur': 'Temperature sensor fault', 'Storing video matrix': 'Video matrix fault',
    'Storing voeding': 'Power supply fault', 'Storing voeding A': 'Power supply A fault', 'Storing voeding B': 'Power supply B fault',
    'Storing windrichting': 'Wind direction sensor fault', 'Stroombewaking laag (R)': 'Current monitoring low', 'Sturing middenperron': 'Control, middle platform',
    'Sturing stationhal': 'Control, station hall', 'Sturing tunnel Oost': 'Control, tunnel east', 'Sturing tunnel West': 'Control, tunnel west',
    'Systeemdeel uit': 'System part off', 'TSD Alarm': 'Train standstill alarm', 'TSD bezet': 'Train standstill section occupied',
    'TSD voorAlarm': 'Train standstill pre-alarm', 'TSS OAheractivatie': 'Train standstill OAW reactivation', 'Telefooncent down': 'Telephone exchange down',
    'Telefooncent groot al': 'Telephone exchange major alarm', 'Telefooncent klein al': 'Telephone exchange minor alarm',
    'Temp. openen rookluik': 'Smoke hatch opening temperature', 'Terugmeldfout': 'Feedback fault', 'Terugmeldfout (R)': 'Feedback fault',
    'Test actief': 'Test active', 'Test geslaagd': 'Test passed', 'Test interval (weken)': 'Test interval (weeks)', 'Test niet geslaagd': 'Test failed',
    'Test onderbroken': 'Test interrupted', 'Testtijd': 'Test time', 'Thermische overbelasting': 'Thermal overload', 'Tijd ongewenst open': 'Time open unintentionally',
    'Totaal open': 'Fully open', 'Trein gedetecteerd': 'Train detected', 'Treinnummer': 'Train number', 'Treinstilstand': 'Train standstill',
    'Treinstilstand A': 'Train standstill A', 'Treinstilstand OA': 'Train standstill OA', 'UPS bedrijf': 'UPS operation', 'Uit': 'Off', 'Uit (STOP)': 'Off (stop)',
    'Uitdraaitijd': 'Run-down time', 'Uitdraaitijd actief': 'Run-down time active', 'Uitgevallen (enkelv.)': 'Failed (single)',
    'Uitval NET-Spanning': 'Mains voltage failure', 'Uitval NET-Spanning+NSA': 'Mains and generator voltage failure', 'Uitval enkele camera': 'Single camera failure',
    'Uitval meerdere cameras': 'Multiple camera failure', 'Uitval voeding A': 'Power supply A failure', 'Uitval voeding A+B': 'Power supply A and B failure',
    'Uitval voeding B': 'Power supply B failure', 'Uren ingeschakeld': 'Hours switched on', 'Verbruik (kWh)': 'Energy consumed (kWh)',
    'Verbruik complex (kWH)': 'Energy consumed, complex (kWh)', 'Verbruik station (kWH)': 'Energy consumed, station (kWh)', 'Vergrend ingeschakeld': 'Lock engaged',
    'Vergrendeling IN': 'Lock on', 'Vergrendeling UIT': 'Lock off', 'Verificatie actief': 'Verification active', 'Verificatie afgewezen': 'Verification rejected',
    'Verificatie vereist': 'Verification required', 'Vert. verlichting IN': 'Delayed lighting on', 'Vert. verlichting UIT': 'Delayed lighting off',
    'Vertragingstijd detectie': 'Detection delay time', 'Vertragingstijd sluiten': 'Closing delay time', 'Verzamelst. niet urgent': 'Common fault, not urgent',
    'Verzamelst. urgent': 'Common fault, urgent', 'Verzamelstoring': 'Common fault', 'Vluchtwegverlichting in': 'Escape route lighting on',
    'Vluchtwegverlichting uit': 'Escape route lighting off', 'Voeding A in': 'Power supply A on', 'Voeding A+B in': 'Power supply A and B on',
    'Voeding B in': 'Power supply B on', 'Voeding uit': 'Power supply off', 'Volgend testmoment (dag)': 'Next test moment (day)',
    'Volgend testmoment (jr)': 'Next test moment (year)', 'Volgend testmoment (min)': 'Next test moment (minute)', 'Volgend testmoment (mnd)': 'Next test moment (month)',
    'Volgend testmoment (uur)': 'Next test moment (hour)', 'Vooralarm': 'Pre-alarm', 'Vrijgeven': 'Release', 'Vullen': 'Filling',
    'Waarschuwingssig. in': 'Warning signal on', 'Waarschuwingssig. uit': 'Warning signal off', 'Waterinlaat storing': 'Water inlet fault',
    'Werkschakelaar bediend': 'Work switch operated', 'Werkzone actief': 'Work zone active', 'Windrichting links': 'Wind direction left',
    'Windrichting rechts': 'Wind direction right', 'handmelder geactiveerd': 'Manual call point activated'}
MELDING_EXPLAIN = {
    'Direct herstel < 36 uur': 'Repair warning (IW): the tube may stay open but the fault must be repaired within 36 hours.',
    'Herstelperiode verlopen': 'The 36-hour repair period of an IW warning has run out without repair.',
    'Sluiten tunnelbuis': 'Immediate-action warning (OAW): the tube must be closed to train traffic.',
    'Geen actie': 'Normal state of the availability indicator: no action is needed.',
    'Niet Beschikbaar': 'The object reports it cannot be used.', 'Niet beschikbaar': 'The object reports it cannot be used.',
    'Ingeschakeld Rechtsom': 'The fan runs in its clockwise direction, pushing air one way through the tube.',
    'Ingeschakeld Linksom': 'The fan runs in its anticlockwise direction, pushing air the other way through the tube.',
    'In': 'The equipment is switched on; for a drainage pump this means the pump is running.',
    'Test actief': 'An automatic test of the object is running.', 'Test geslaagd': 'The automatic test of the object passed.',
    'Test niet geslaagd': 'The automatic test of the object failed.', 'Test onderbroken': 'The automatic test was interrupted before a result.',
    'Verzamelstoring': 'A common fault: one or more underlying faults of the object are active.',
    'Treinstilstand': 'A train has stopped in a monitored tunnel section.', 'Uitdraaitijd actief': 'The fan is still turning down after being switched off.',
    'Thermische overbelasting': 'The motor protection reports thermal overload.', 'Motorstroom te laag': 'The motor draws less current than expected while running.',
}


STOP_WORDS = {'and', 'the', 'of', 'a', 'an', 'to', 'in', 'on', 'at', 'for', 'with', 'near', 'or', 'by', 'from'}


def short(text, limit=25):
    if len(text) <= limit:
        return text
    words = text.split(' ')
    out = ''
    for w in words:
        if len(out) + len(w) + (1 if out else 0) > limit:
            break
        out = (out + ' ' + w).strip()
    out = (out or text[:limit]).rstrip(',;: ')
    words = out.split(' ')
    while len(words) > 1 and words[-1].lower() in STOP_WORDS:
        words.pop()
    return ' '.join(words).rstrip(',;: ')


def melding_label(text):
    if text is None:
        return ('Empty message', 'Empty message', 'The source row carries no message text.')
    if text.startswith('[suppressed category'):
        return ('Suppressed free-text category', 'Suppressed category', 'A free-text message category that is not shown for privacy; only a stable hash is kept.')
    for pattern, label, expl in MELDING_PATTERNS:
        m = re.match(pattern, text)
        if m:
            return (label.format(*m.groups()), short(label.format(*m.groups())), expl.format(*m.groups()))
    label = MELDING.get(text) or MELDING.get(text.strip())
    if label is None:
        return None
    if text in MELDING_EXPLAIN:
        expl = MELDING_EXPLAIN[text]
    else:
        low = label.lower()
        if any(k in low for k in ('fault', 'failure', 'error')):
            expl = f'Fault message: {low}; it starts when the fault appears and ends when it clears.'
        elif 'test' in low:
            expl = f'Message about automatic testing: {low}.'
        elif low.startswith('mode') or ' mode' in low:
            expl = f'Operating mode message: {low}.'
        elif any(k in low for k in ('time', 'interval', 'number of', 'hours', 'kwh', 'moment', 'starts at', 'temperature', 'hysteresis')):
            expl = f'Setting or counter reported by the control system: {low}.'
        elif 'alarm' in low:
            expl = f'Alarm message: {low}.'
        else:
            expl = f'State message reported by the control system: {low}.'
    return (label, short(label), expl)


def klasse_label(value):
    v = value if value is not None else ''
    m = re.match(r'^(\d+)\[-\]$', v)
    if m:
        return (f'Value {m.group(1)} (no unit)', f'Value {m.group(1)}', 'Class field that carries a setting value without unit instead of a message class.')
    m = re.match(r'^(\d+)(h|min|sec)$', v)
    if m:
        unit = {'h': 'hours', 'min': 'minutes', 'sec': 'seconds'}[m.group(2)]
        return (f'Value {m.group(1)} {unit}', f'{m.group(1)} {unit}', 'Class field that carries a time setting instead of a message class.')
    label = KLASSE.get(v)
    if label is None:
        return None
    return (label, short(label), KLASSE_EXPLAIN.get(v, f'Message class {label.lower()}.'))


def build_labels(con):
    """Return dim_label rows for every label type (all values in scope)."""
    from f2_common import rows_of
    out = []

    def add(kind, raw, label, short_label, explanation, source):
        out.append(dict(label_type=kind, raw_value=raw, label_en=label, short_label_en=short(short_label), explanation_en=explanation, source=source))

    dictionary_systems = {r['system_code']: r['name_nl'] for r in rows_of(con, 'SELECT system_code,name_nl FROM dim_system')}
    codes = {r['c'] for r in rows_of(con, 'SELECT DISTINCT system_code c FROM dim_object UNION SELECT DISTINCT system_code FROM dim_signal')}
    for code in sorted(c for c in codes if c):
        label, expl = SYSTEMS.get(code, (None, None))
        if label is None:
            label, expl = f'System {code}', f'Installation family {code}; no dictionary description is available.'
        add('system_code', code, label, label, expl, 'proposal' if dictionary_systems.get(code) else 'proposal (no dictionary row)')
    for (cls,) in con.execute('SELECT DISTINCT object_class FROM dim_object ORDER BY 1').fetchall():
        label = CLASS_LABEL.get(cls, cls).capitalize() if cls != 'ups' else 'UPS (battery backup power)'
        add('object_class', cls, label, label, CLASS_EXPLANATION.get(cls, f'Objects of class {cls}.'), 'proposal')
    for (q,) in con.execute('SELECT DISTINCT quantity FROM dim_signal ORDER BY 1').fetchall():
        label, sl, expl = QUANTITIES.get(q, (q, q, f'Measured quantity {q}.'))
        add('quantity', q, label, sl, expl, 'proposal')
    for (u,) in con.execute('SELECT DISTINCT unit FROM dim_signal ORDER BY 1').fetchall():
        label, sl, expl = UNITS.get(u, (u, u, f'Unit {u}.'))
        add('unit', u, label, sl, expl, 'proposal')
    meldingen = rows_of(con, """SELECT melding FROM (SELECT melding,count(*) n FROM fact_event GROUP BY 1 ORDER BY 2 DESC,1 LIMIT 100)
        UNION SELECT DISTINCT state FROM fact_episode""")
    for r in sorted(meldingen, key=lambda r: r['melding'] or ''):
        res = melding_label(r['melding'])
        if res is None:
            res = (f"Untranslated: {r['melding']}", r['melding'], 'Logbook message without a proposed translation yet.')
        add('melding', r['melding'], res[0], res[1], res[2], 'proposal' if not res[0].startswith('Untranslated') else 'missing')
    for (k,) in con.execute('SELECT DISTINCT coalesce(klasse,\'\') FROM fact_event ORDER BY 1').fetchall():
        res = klasse_label(k) or (f'Untranslated: {k}', k, 'Message class without a proposed translation yet.')
        add('klasse', k, res[0], res[1], res[2], 'proposal')
    for (rv,) in con.execute('SELECT DISTINCT coalesce(richting,\'\') FROM fact_event ORDER BY 1').fetchall():
        label, expl = RICHTING.get(rv, (f'Untranslated: {rv}', 'Direction value without a proposed translation yet.'))
        add('richting', rv, label, label, expl, 'proposal')
    for (fg,) in con.execute('SELECT DISTINCT family_group FROM fact_episode ORDER BY 1').fetchall():
        label, expl = FAMILY[fg]
        add('family_group', fg, label, label, expl, 'proposal')
    for (w,) in con.execute('SELECT DISTINCT "window" FROM dim_calendar ORDER BY 1').fetchall():
        label, expl = WINDOW[w]
        add('window', w, label, label, expl, 'proposal')
    locations = {r['bouwdeelcode']: r['locatie'] for r in _sheet('Bouwdeelcodes')}
    expanded = {}
    for code, loc in locations.items():
        for part in re.findall(r'T\.\d+', code or ''):
            expanded[part] = loc
    for (bp,) in con.execute('SELECT DISTINCT building_part FROM dim_object WHERE building_part IS NOT NULL ORDER BY 1').fetchall():
        label = BUILDING.get(bp, bp)
        add('building_part', bp, label, label, f"Building part {bp}: {label.lower()}" + (f" (dictionary location: {expanded[bp]})." if bp in expanded else '.'), 'dictionary' if bp in expanded else 'proposal')
    for (z,) in con.execute("SELECT DISTINCT zone FROM fact_event WHERE zone IS NOT NULL ORDER BY 1").fetchall():
        add('zone', z, *zone_label(z), 'proposal')
    for wt, (label, expl) in WINDOW_TYPE.items():
        add('window_type', wt, label, label, expl, 'proposal')
    return out


def zone_label(z):
    if z in ZONES:
        return (ZONES[z], ZONES[z], f'Zone {z} in the source data: {ZONES[z].lower()}.')
    if z == '':
        return ('No zone', 'No zone', 'The source row has no zone.')
    m = re.match(r'^TRPH-(\d|SM)([OW]?)$', z)
    if m:
        side = {'O': ' east', 'W': ' west', '': ''}[m.group(2)]
        name = f"Stairwell {m.group(1)}{side}" if m.group(1) != 'SM' else 'Stairwell near the station'
        return (name, name, f'Zone {z}: stairwell of an emergency exit, numbered from south to north.')
    m = re.match(r'^TR-(S?\d)([OWM]?)$', z)
    if m:
        side = {'O': ' east', 'W': ' west', 'M': ' middle', '': ''}[m.group(2)]
        name = f"Technical room {m.group(1)}{side}"
        return (name, name, f'Zone {z}: technical room with installations, in the closed tunnel (TR-n) or at the station (TR-Sn).')
    return (f'Zone {z}', f'Zone {z}', f'Zone {z} in the source data.')


def _sheet(name):
    from f2_common import load_dictionary_sheet
    return load_dictionary_sheet(name)
