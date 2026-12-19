# Design notes

Shadow Portfolio is used by a fund house's investment committee to judge people on evidence, and by those
people to run a paper book. Every screen exists to answer one question: is this person better than the fund?
The design follows from that.

## Principle: lead with the verdict

Each main screen opens with one plain sentence, set large in a serif, that states the answer with its numbers:
"Aditya Menon leads, 0.98 pp a year ahead of the fund. Too close to call yet." Everything below the sentence is
the evidence for it, quiet and orderly. The verdict sentence is the one bold element; nothing else competes.

## Colour

| Token | Light | Use |
|---|---|---|
| Ink | `#14213D` | Text, the navigation rail, primary buttons |
| Paper | `#F3F5F8` | Page background |
| Surface | `#FFFFFF` | Panels, tables |
| Shadow teal | `#0E7C7B` | The manager's own line and focus: "the shadow" |
| Saffron | `#C98204` | The real fund, wherever it appears |
| Slate | `#8792A6` | The index, dashed |
| Gain / loss | `#1E7F4F` / `#B8372B` | Signed numbers only |

The dark theme keeps the same roles on an ink-navy ground (`#0F1830`), never pure black.

## Type

- **Newsreader** (variable, optical sizes) for the verdict sentence and page titles only.
- **Instrument Sans** (variable weight and width) for everything else. Numbers use tabular figures, so columns
  line up without a monospace face. The condensed width is used in dense tables.
- Labels are sentence case. No all-caps eyebrows and no monospace data labels.

## Layout

```
┌──────┬────────────────────────────────────────────────────────┐
│ rail │ Programme name, small                                  │
│      │ The verdict sentence, large serif ......................│
│      │ Supporting line: as of date, comparison                 │
│      │ ┌ stat strip: one surface, divided, 4-6 figures ───────┐│
│      │ └──────────────────────────────────────────────────────┘│
│      │ Evidence: chart (wide) | ranking or mix (narrow)       │
│      │ Tables and details                                     │
└──────┴────────────────────────────────────────────────────────┘
```

Content is left aligned. Numbers are right aligned. Panels have one radius (8px); controls 6px; only status
tags are pills. Panels carry a hairline border and no shadow.

## Words

Plain verbs and the reader's vocabulary: "vs the fund", "ahead", "behind", "too close to call". Buttons name the
action ("Place order", "Download CSV"). Errors say what happened and what to do.
