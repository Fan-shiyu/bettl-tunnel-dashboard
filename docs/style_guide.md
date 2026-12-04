# EDA chart style guide

Charts use local time in Europe/Amsterdam. UTC instants are converted before display. Visible equipment names omit source codes; hover text may include source identifiers. Use plain English and explain railway terms when introduced.

The fixed Okabe-Ito system palette is public address and alarm `#D55E00`, fire main `#0072B2`, fire alarm panel `#E69F00`, train standstill detection `#009E73`, tube lighting `#F0E442`, smoke exhaust `#CC79A7`, tunnel ventilation `#56B4E9`, and other or unattributed systems `#999999`.

Each chart title states a supported takeaway and falls back to a neutral description for empty data. The subtitle states the period, location, minimum duration and commissioning setting. Axes state units. A dashed vertical line marks the labelled 36-hour repair limit on duration and recovery charts. Source notes appear immediately under every chart and reflect the active dates.

Hours use one decimal and thousands separators. Hover text also gives readable duration, such as 20.0 days or 5 minutes. Warning events longer than 24 hours have separate start and end panels. Empty selections use the shared empty-state sentence from `style.py`.

Use Plotly with local assets and no remote fonts, images or maps. At 1440 pixels, leave sufficient margins for long English system labels, wrap subtitles and keep legends outside plotting marks. The application never exposes raw logbook messages, person names or initials.

Debug chart fingerprints hash the source result records, with floats rounded to six decimals and rows sorted by all columns. This makes URL and widget states directly comparable with registered function output.
