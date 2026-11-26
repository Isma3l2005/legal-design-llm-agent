// Swiss Editorial Legal-Design A4 Print Brief (Typst Native)
// Consumes any arbitrary ContractIR v2 JSON directly via json(sys.inputs.ir) — zero escaping.

#let ir-path = sys.inputs.at("ir", default: "../samples/mandat_suisse_ir.json")
#let data = json(ir-path)

// ── Palette (Swiss Editorial Legal Design) ──────────────────────────────────
#let c-navy = rgb("#1F3A5F")
#let c-navy-soft = rgb("#EEF3F9")
#let c-navy-border = rgb("#C9D7E8")
#let c-amber = rgb("#8A5A00")
#let c-amber-soft = rgb("#FDF6E9")
#let c-amber-border = rgb("#E9D3A3")
#let c-green = rgb("#1E5631")
#let c-green-soft = rgb("#EDF6F0")
#let c-green-border = rgb("#BDD8C6")
#let c-red = rgb("#9B1C1C")
#let c-red-soft = rgb("#FBF0F0")
#let c-red-border = rgb("#E8C2C2")
#let c-ink = rgb("#1A1D21")
#let c-muted = rgb("#4B5563")
#let c-subtle = rgb("#6B7280")
#let c-tint = rgb("#F6F8FB")
#let c-rule = rgb("#E4E2DC")
#let c-white = rgb("#FFFFFF")

// ── Font Stacks ─────────────────────────────────────────────────────────────
#let f-serif = ("Charter", "Georgia", "Times New Roman")
#let f-sans = ("Helvetica Neue", "Arial", "Liberation Sans")
#let f-mono = ("Menlo", "SF Mono", "Courier New")

// ── Sanitization & Defensive JSON Accessors ─────────────────────────────────
// Strip stray non-Latin LLM glitch tokens (Arabic, Cyrillic, Hebrew, Indic,
// CJK, Kana, Hangul, replacement char U+FFFD, control chars) while preserving
// all Latin/French characters, CHF/€/$, §, °, –, —, •, ⚠, ✓, →, quotes, etc.
#let clean-text(s) = {
  if s == none { "" } else {
    str(s)
      .replace(regex("[\u{0000}-\u{0008}\u{000B}\u{000C}\u{000E}-\u{001F}\u{0400}-\u{052F}\u{0590}-\u{05FF}\u{0600}-\u{06FF}\u{0750}-\u{077F}\u{08A0}-\u{08FF}\u{0900}-\u{0EFF}\u{1100}-\u{11FF}\u{3000}-\u{318F}\u{3400}-\u{4DBF}\u{4E00}-\u{9FFF}\u{AC00}-\u{D7AF}\u{F900}-\u{FAFF}\u{FB50}-\u{FDFF}\u{FE70}-\u{FEFF}\u{FFFD}]+"), "")
      .replace(regex(" {2,}"), " ")
      .trim()
  }
}

// Authentic French narrow no-break space (espace fine insécable) before %, :, ;, ?, !
#let fr(s) = {
  clean-text(s)
    .replace("\u{00A0}%", "\u{202F}%")
    .replace("\u{00A0}:", "\u{202F}:")
    .replace("\u{00A0};", "\u{202F};")
    .replace("\u{00A0}?", "\u{202F}?")
    .replace("\u{00A0}!", "\u{202F}!")
    .replace(" %", "\u{202F}%")
    .replace(" :", "\u{202F}:")
    .replace(" ;", "\u{202F};")
    .replace(" ?", "\u{202F}?")
    .replace(" !", "\u{202F}!")
}

#let str-at(m, k, default: "") = {
  if type(m) != dictionary { default } else {
    let v = m.at(k, default: none)
    if v == none { default } else {
      let cleaned = clean-text(str(v))
      if cleaned == "" { default } else { cleaned }
    }
  }
}

#let fr-at(m, k, default: "") = fr(str-at(m, k, default: default))

#let list-at(m, k) = {
  if type(m) != dictionary { () } else {
    let v = m.at(k, default: ())
    if type(v) == array { v } else { () }
  }
}

#let dict-list-at(m, k) = list-at(m, k).filter(x => type(x) == dictionary)

#let dict-at(m, k) = {
  if type(m) != dictionary { (:) } else {
    let v = m.at(k, default: (:))
    if type(v) == dictionary { v } else { (:) }
  }
}

#let num-at(m, k, default: 0) = {
  if type(m) != dictionary { default } else {
    let v = m.at(k, default: default)
    if type(v) == int or type(v) == float { v } else { default }
  }
}

#let bool-at(m, k, default: true) = {
  if type(m) != dictionary { default } else {
    let v = m.at(k, default: default)
    if type(v) == bool { v } else { default }
  }
}

#let fmt-num(n) = if n < 10 { "0" + str(n) } else { str(n) }

// ── Helpers & Data Lookups ──────────────────────────────────────────────────
#let clause-map = {
  let m = (:)
  for cl in dict-list-at(data, "clauses") {
    let cid = str-at(cl, "id")
    if cid != "" {
      m.insert(cid, str-at(cl, "number"))
    }
  }
  m
}

#let clause-label(cid) = {
  let clean-id = clean-text(cid)
  if clean-id == "" { "" } else {
    let num = clause-map.at(clean-id, default: clean-id)
    if num == "" { clean-id }
    else if num.starts-with("Annexe") or num.starts-with("Avenant") or num.starts-with("Cl.") or num.starts-with("Art.") { num }
    else { "Cl. " + num }
  }
}

#let status-meta(st) = {
  if st == "lawyer_approved" {
    (label: "Approuvé avocat", fg: c-green, bg: c-green-soft, bd: c-green-border)
  } else if st == "draft_template" {
    (label: "Brouillon modèle", fg: c-amber, bg: c-amber-soft, bd: c-amber-border)
  } else {
    (label: "Prêt pour revue", fg: c-navy, bg: c-navy-soft, bd: c-navy-border)
  }
}

#let severity-meta(sev) = {
  if sev == "high" {
    (label: "RISQUE ÉLEVÉ", fg: c-red, bg: c-red-soft, bd: c-red-border)
  } else if sev == "low" {
    (label: "VIGILANCE FAIBLE", fg: c-green, bg: c-green-soft, bd: c-green-border)
  } else {
    (label: "RISQUE MODÉRÉ", fg: c-amber, bg: c-amber-soft, bd: c-amber-border)
  }
}

#let money-accent(kind) = {
  if kind == "penalty" { c-red }
  else if kind == "cap" { c-amber }
  else { c-navy }
}

#let time-accent(kind) = {
  if kind == "deadline" { c-amber }
  else if kind == "duration" { c-green }
  else if kind == "notice" { c-red }
  else { c-navy }
}

// Section marker for running headers
#let section-marker(lbl) = [#metadata(lbl) <sec-marker>]

// ── Reusable Editorial UI Primitives ────────────────────────────────────────
#let pill(body, fg: c-navy, bg: c-navy-soft, bd: c-navy-border, dash: none, size: 7pt, wrap: false) = {
  let stroke-spec = if dash != none {
    (paint: bd, thickness: 0.65pt, dash: dash)
  } else {
    0.5pt + bd
  }
  let inner = text(font: f-sans, size: size, weight: "semibold", fill: fg, tracking: 0.02em, hyphenate: false, body)
  if wrap {
    block(
      width: auto,
      breakable: false,
      fill: bg,
      stroke: stroke-spec,
      radius: 2pt,
      inset: (x: 4.5pt, y: 2pt),
      inner,
    )
  } else {
    box(
      fill: bg,
      stroke: stroke-spec,
      radius: 2pt,
      inset: (x: 4.5pt, y: 1.8pt),
      baseline: 15%,
      inner,
    )
  }
}

#let clause-pill(cid, size: 6.8pt, wrap: false) = {
  let lbl = clause-label(cid)
  if lbl != "" {
    pill(lbl, fg: c-navy, bg: c-navy-soft, bd: c-navy-border, size: size, wrap: wrap)
  }
}

#let unbound-pill(size: 6.2pt, wrap: false) = pill(
  "⚠ Non lié",
  fg: c-red,
  bg: c-red-soft,
  bd: c-red-border,
  size: size,
  wrap: wrap,
)

#let unresolved-date-pill(size: 6.2pt, wrap: false) = pill(
  "? Date non fixée",
  fg: c-amber,
  bg: c-amber-soft,
  bd: c-amber,
  dash: (2.2pt, 1.4pt),
  size: size,
  wrap: wrap,
)

#let statute-pill(st, size: 6.8pt, wrap: false) = {
  if type(st) == dictionary {
    let lbl = str-at(st, "label")
    let url = str-at(st, "official_url")
    let st-state = str-at(st, "state")
    let verified = st-state == "verified_statute"
    let cited-unverified = st-state == "cited_unverified"
    let display = if verified {
      if lbl != "" { "✓ " + lbl } else { "✓ Vérifié" }
    } else if cited-unverified {
      if lbl != "" { lbl + " · Non vérifié Fedlex" } else { "Non vérifié Fedlex" }
    } else {
      if lbl != "" { lbl } else { "Source légale" }
    }
    let content = if verified {
      pill(display, fg: c-green, bg: c-green-soft, bd: c-green-border, size: size, wrap: wrap)
    } else {
      pill(display, fg: c-amber, bg: c-amber-soft, bd: c-amber, dash: (2.2pt, 1.4pt), size: size, wrap: wrap)
    }
    if url != "" { link(url, content) } else { content }
  }
}

#let section-heading(kicker, title, right-note: none) = block(
  width: 100%,
  sticky: true,
  breakable: false,
  above: 0pt,
  below: 6.5pt,
)[
  #set par(justify: false)
  #set text(hyphenate: false)
  #grid(
    columns: (1fr, auto),
    column-gutter: 8pt,
    align: (left + bottom, right + bottom),
    [
      #text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.1em, upper(kicker))
      #v(2pt, weak: true)
      #text(font: f-serif, size: 13pt, weight: "bold", fill: c-ink, title)
    ],
    if right-note != none and right-note != "" {
      text(font: f-sans, size: 7.5pt, fill: c-subtle, right-note)
    },
  )
  #v(4pt, weak: true)
  #line(length: 100%, stroke: 0.75pt + c-rule)
]

#let mini-heading(kicker, right-note: none) = block(
  width: 100%,
  sticky: true,
  breakable: false,
  above: 0pt,
  below: 4.5pt,
)[
  #set par(justify: false)
  #set text(hyphenate: false)
  #grid(
    columns: (1fr, auto),
    column-gutter: 8pt,
    align: (left + bottom, right + bottom),
    text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.1em, upper(kicker)),
    if right-note != none and right-note != "" {
      text(font: f-sans, size: 7pt, fill: c-subtle, right-note)
    },
  )
]

// ── Document Metadata & Layout Slices ───────────────────────────────────────
#let doc-title = str-at(data, "title", default: "Synthèse contractuelle")
#let doc-id = str-at(data, "doc_id")
#let doc-jurisdiction = str-at(data, "jurisdiction", default: "CH")
#let raw-lang = lower(str-at(data, "language", default: "fr"))
#let doc-lang = if raw-lang.len() >= 2 and raw-lang.slice(0, 2) in ("fr", "en", "de", "it", "es") {
  raw-lang.slice(0, 2)
} else {
  "fr"
}
#let audit = dict-at(data, "audit")

#let doc-status = str-at(data, "status", default: "review_ready")
#let n-placeholders = calc.max(
  num-at(data, "template_placeholders", default: 0),
  num-at(audit, "template_placeholders", default: 0),
)
#let is-draft-template = doc-status == "draft_template" or n-placeholders > 0
#let effective-status = if is-draft-template { "draft_template" } else { doc-status }

#let parties = dict-list-at(data, "parties")
#let money-terms = dict-list-at(data, "money_terms")
#let time-terms = dict-list-at(data, "time_terms")
#let decision-gates = dict-list-at(data, "decision_gates")
#let obligations = dict-list-at(data, "obligations")
#let risks = dict-list-at(data, "risks")
#let sections = dict-list-at(data, "sections")
#let statutes = dict-list-at(data, "statutes")
#let unresolved = list-at(data, "unresolved_notes").map(n => clean-text(n)).filter(n => n != "")

#let has-time = time-terms.len() > 0
#let has-ob = obligations.len() > 0
#let has-risks = risks.len() > 0
#let has-ops = has-time or has-ob or has-risks
#let has-sections = sections.len() > 0
#let has-gates = decision-gates.len() > 0

#let idx-time = if has-time { 1 } else { 0 }
#let idx-ob = idx-time + (if has-ob { 1 } else { 0 })
#let idx-risks = idx-ob + (if has-risks { 1 } else { 0 })
#let idx-sections = idx-risks + (if has-sections { 1 } else { 0 })
#let idx-statutes = idx-sections + 1

#let header-title = {
  let cls = doc-title.clusters()
  if cls.len() > 75 { cls.slice(0, 72).join() + "…" } else { doc-title }
}

#set document(
  title: doc-title,
  author: "Legal Design Engine · ContractIR v" + str-at(data, "schema_version", default: "2.0.0"),
)

#set page(
  paper: "a4",
  margin: (top: 18.5mm, bottom: 18.5mm, left: 18mm, right: 18mm),
  header-ascent: 32%,
  footer-descent: 32%,
  header: context {
    if counter(page).get().first() > 1 {
      let pg = here().page()
      let markers = query(<sec-marker>)
      let on-pg = markers.filter(m => m.location().page() == pg)
      let prev-pg = markers.filter(m => m.location().page() < pg)
      let sec-lbl = if on-pg.len() > 0 {
        on-pg.first().value
      } else if prev-pg.len() > 0 {
        prev-pg.last().value
      } else {
        "SYNTHÈSE JURIDIQUE"
      }
      set text(font: f-sans, size: 7.2pt, hyphenate: false)
      set par(justify: false)
      block(
        width: 100%,
        stroke: (bottom: 0.5pt + c-rule),
        inset: (bottom: 4pt),
      )[
        #grid(
          columns: (1fr, auto),
          gutter: 12pt,
          align: (left + bottom, right + bottom),
          text(fill: c-subtle, header-title),
          text(fill: c-navy, weight: "semibold", tracking: 0.08em, upper(sec-lbl)),
        )
      ]
    }
  },
  footer: context {
    if counter(page).get().first() > 1 {
      set text(font: f-sans, size: 7.2pt, fill: c-subtle, hyphenate: false)
      set par(justify: false)
      block(
        width: 100%,
        stroke: (top: 0.5pt + c-rule),
        inset: (top: 4pt),
      )[
        #grid(
          columns: (1fr, auto),
          align: (left + top, right + top),
          [Document confidentiel · Synthèse juridique (#doc-jurisdiction)#if doc-id != "" [ · Réf. #doc-id]],
          text(fill: c-ink, weight: "semibold", counter(page).display("1 / 1", both: true)),
        )
      ]
    }
  },
)

#set text(
  font: f-serif,
  size: 10.2pt,
  fill: c-ink,
  lang: doc-lang,
  hyphenate: true,
  costs: (widow: 100%, orphan: 100%),
)

#set par(
  justify: true,
  leading: 0.56em,
  spacing: 0.7em,
)

#show heading: set block(sticky: true)
#show link: set text(fill: c-navy)

// ============================================================================
// PAGE 1 — EXECUTIVE COVER
// ============================================================================
#section-marker("Synthèse exécutive")

// Draft template warning banner at top of Page 1
#if is-draft-template [
  #block(
    width: 100%,
    breakable: false,
    fill: c-amber-soft,
    stroke: (left: 3pt + c-amber, top: 0.6pt + c-amber-border, right: 0.6pt + c-amber-border, bottom: 0.6pt + c-amber-border),
    radius: (right: 2.5pt),
    inset: (x: 9pt, y: 5.5pt),
  )[
    #set par(justify: false, leading: 0.42em)
    #set text(hyphenate: false)
    #text(
      font: f-sans,
      size: 7.6pt,
      weight: "bold",
      fill: c-amber,
      tracking: 0.02em,
      "⚠ MODÈLE NON COMPLÉTÉ — " + str(n-placeholders) + " champ(s) à remplir — Document non signable en l'état",
    )
  ]
  #v(7pt)
]

#let st-info = status-meta(effective-status)
#let n-verified-claims = num-at(audit, "verified_contract_claims", default: 0)
#let n-verified-statutes = num-at(audit, "verified_statutes", default: 0)
#let n-unbound = num-at(audit, "unbound_claims", default: 0)
#let is-contract-only = upper(doc-jurisdiction) == "CONTRACT_ONLY"

// Eyebrow & verification badges
#block(width: 100%, breakable: false)[
  #set par(justify: false)
  #set text(hyphenate: false)
  #grid(
    columns: (1fr, auto),
    column-gutter: 8pt,
    align: (left + horizon, right + horizon),
    text(
      font: f-sans,
      size: 7.5pt,
      weight: "bold",
      fill: c-navy,
      tracking: 0.12em,
      upper("Brief juridique · " + doc-jurisdiction + (if doc-id != "" { " · " + doc-id } else { "" })),
    ),
    stack(
      dir: ltr,
      spacing: 4.5pt,
      pill(st-info.label, fg: st-info.fg, bg: st-info.bg, bd: st-info.bd, size: 7pt),
      if n-unbound > 0 {
        pill("⚠ " + str(n-unbound) + " non lié(s)", fg: c-red, bg: c-red-soft, bd: c-red-border, size: 7pt)
      },
      pill(
        "✓ " + str(n-verified-claims) + " faits · " + (if is-contract-only { "strictement contractuel" } else { str(n-verified-statutes) + " statuts Fedlex" }),
        fg: if n-verified-claims > 0 or n-verified-statutes > 0 { c-green } else { c-navy },
        bg: if n-verified-claims > 0 or n-verified-statutes > 0 { c-green-soft } else { c-navy-soft },
        bd: if n-verified-claims > 0 or n-verified-statutes > 0 { c-green-border } else { c-navy-border },
        size: 7pt,
      ),
    ),
  )
]

#v(6pt)

// Display Title (never hyphenated)
#block(width: 100%, breakable: false)[
  #set par(justify: false, leading: 0.35em)
  #text(font: f-serif, size: 19pt, weight: "bold", fill: c-ink, hyphenate: false, doc-title)
]

#v(5.5pt)

// Swiss Navy Accent Bar
#grid(
  columns: (28mm, 1fr),
  align: horizon,
  rect(width: 28mm, height: 2.4pt, fill: c-navy),
  line(length: 100%, stroke: 0.5pt + c-rule),
)

#v(6pt)

// Reader Question
#let reader-q = fr-at(data, "reader_question")
#if reader-q != "" [
  #block(width: 100%, breakable: false)[
    #set par(justify: false, leading: 0.46em)
    #text(font: f-serif, size: 10pt, style: "italic", fill: c-muted, hyphenate: false, reader-q)
  ]
  #v(6.5pt)
]

// Dynamic Parties & Jurisdiction Metadata Strip (handles 0, 1, 2, 3, 4+ parties cleanly)
#let gov-law = fr-at(data, "governing_law")
#let forum = fr-at(data, "forum")
#if parties.len() > 0 or gov-law != "" or forum != "" [
  #block(
    width: 100%,
    breakable: parties.len() > 6,
    stroke: (top: 0.6pt + c-rule, bottom: 0.6pt + c-rule),
    inset: (y: 6pt),
  )[
    #set par(justify: false, leading: 0.4em)
    #set text(hyphenate: false)
    #if parties.len() > 0 [
      #let p-cols = if parties.len() == 1 { (1fr,) } else { (1fr, 1fr) }
      #grid(
        columns: p-cols,
        column-gutter: 12pt,
        row-gutter: 9pt,
        align: top,
        ..parties.map(p => {
          let p-role = fr-at(p, "role", default: "Partie")
          let p-cid = str-at(p, "clause_id")
          let p-name = fr-at(p, "legal_name")
          let p-dom = fr-at(p, "domicile")
          block(width: 100%, above: 0pt, below: 0pt)[
            #grid(
              columns: (auto, 1fr),
              column-gutter: 5pt,
              align: horizon,
              text(font: f-sans, size: 6.7pt, weight: "bold", fill: c-subtle, tracking: 0.08em, upper(p-role)),
              clause-pill(p-cid, size: 6.4pt),
            )
            #v(2pt, weak: true)
            #if p-name != "" [
              #text(font: f-sans, size: 8.6pt, weight: "semibold", fill: c-ink, p-name)
            ] else [
              #text(font: f-sans, size: 8.4pt, style: "italic", fill: c-subtle, "[Partie non identifiée]")
            ]
            #if p-dom != "" [
              #text(font: f-sans, size: 7.9pt, fill: c-muted, " · " + p-dom)
            ]
          ]
        }),
      )
    ]
    #if gov-law != "" or forum != "" [
      #if parties.len() > 0 [
        #v(4.5pt, weak: true)
        #line(length: 100%, stroke: 0.4pt + c-rule)
        #v(4.5pt, weak: true)
      ]
      #grid(
        columns: if gov-law != "" and forum != "" { (1fr, 1fr) } else { (1fr,) },
        column-gutter: 12pt,
        align: top,
        ..if gov-law != "" {
          ([
            #text(font: f-sans, size: 6.6pt, weight: "bold", fill: c-subtle, tracking: 0.08em, upper("Droit applicable"))
            #v(1.5pt, weak: true)
            #text(font: f-sans, size: 8.1pt, weight: "semibold", fill: c-navy, gov-law)
          ],)
        } else { () },
        ..if forum != "" {
          ([
            #text(font: f-sans, size: 6.6pt, weight: "bold", fill: c-subtle, tracking: 0.08em, upper("For & juridiction"))
            #v(1.5pt, weak: true)
            #text(font: f-sans, size: 7.9pt, fill: c-muted, forum)
          ],)
        } else { () },
      )
    ]
  ]
  #v(7pt)
]

// Executive Answer Callout Box
#let exec-answer = fr-at(data, "executive_answer")
#if exec-answer != "" [
  #block(
    width: 100%,
    breakable: exec-answer.clusters().len() > 1400,
    fill: c-tint,
    stroke: (left: 3pt + c-navy, top: 0.5pt + c-rule, right: 0.5pt + c-rule, bottom: 0.5pt + c-rule),
    radius: (right: 3pt),
    inset: (x: 10.5pt, y: 7.5pt),
  )[
    #text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.1em, hyphenate: false, upper("Réponse exécutive"))
    #v(3pt, weak: true)
    #set par(justify: true, leading: 0.5em)
    #text(font: f-serif, size: 9.7pt, fill: c-ink, exec-answer)
  ]
  #v(8pt)
]

// Key Financial Figures Grid (only if money_terms non-empty)
#if money-terms.len() > 0 [
  #mini-heading("Repères financiers & plafonds clés")
  #let n-cols = calc.min(4, money-terms.len())
  #grid(
    columns: (1fr,) * n-cols,
    column-gutter: 7pt,
    row-gutter: 7pt,
    ..money-terms.map(m => {
      let m-state = str-at(m, "state", default: "verified_contract")
      let is-unbound = m-state == "unbound"
      let acc = if is-unbound { c-red } else { money-accent(str-at(m, "kind", default: "amount")) }
      let m-note = fr-at(m, "note")
      let m-tax = fr-at(m, "tax_basis")
      let m-cid = str-at(m, "clause_id")
      grid.cell(
        fill: if is-unbound { c-red-soft } else { c-white },
        stroke: (
          top: 2pt + acc,
          left: 0.5pt + (if is-unbound { c-red-border } else { c-rule }),
          right: 0.5pt + (if is-unbound { c-red-border } else { c-rule }),
          bottom: 0.5pt + (if is-unbound { c-red-border } else { c-rule }),
        ),
        inset: (x: 7pt, y: 6pt),
      )[
        #set par(justify: false, leading: 0.4em)
        #set text(hyphenate: false)
        #grid(
          columns: (1fr, auto),
          column-gutter: 4pt,
          align: (left + top, right + top),
          text(font: f-sans, size: 6.2pt, weight: "bold", fill: c-subtle, tracking: 0.03em, upper(fr-at(m, "label"))),
          clause-pill(m-cid, size: 6.3pt),
        )
        #v(3.5pt, weak: true)
        #text(font: f-sans, size: 12.6pt, weight: "bold", fill: acc, number-width: "tabular", fr-at(m, "amount_display", default: "—"))
        #if m-tax != "" [
          #v(1.5pt, weak: true)
          #text(font: f-sans, size: 7.1pt, fill: c-subtle, m-tax)
        ]
        #if is-unbound [
          #v(3pt, weak: true)
          #unbound-pill(size: 6pt, wrap: true)
        ]
        #if m-note != "" [
          #v(3pt, weak: true)
          #line(length: 100%, stroke: 0.4pt + (if is-unbound { c-red-border } else { c-rule }))
          #v(2.5pt, weak: true)
          #text(font: f-sans, size: 7.2pt, fill: c-muted, m-note)
        ]
      ]
    })
  )
  #v(8.5pt)
]

// Native Typst Decision Gates Visual Block (only if decision_gates non-empty)
#if has-gates [
  #mini-heading(
    "Portes de décision & arbitrages contractuels",
    right-note: "Branches opérationnelles · règle du silence · réserves",
  )

  #for (idx, g) in decision-gates.enumerate() {
    let g-state = str-at(g, "state", default: "verified_contract")
    let is-unbound = g-state == "unbound"
    let g-title = fr-at(g, "title")
    let g-question = fr-at(g, "question")
    let g-true = fr-at(g, "if_true", default: "—")
    let g-false = fr-at(g, "if_false", default: "—")
    let g-silence = fr-at(g, "silence_rule")
    let g-exc = fr-at(g, "exception")
    let g-cid = str-at(g, "clause_id")
    let g-len = g-title.clusters().len() + g-question.clusters().len() + g-true.clusters().len() + g-false.clusters().len() + g-silence.clusters().len() + g-exc.clusters().len()

    block(
      width: 100%,
      breakable: g-len > 1200,
      fill: c-white,
      stroke: if is-unbound { 0.75pt + c-red-border } else { 0.6pt + c-rule },
      radius: 3pt,
      clip: true,
    )[
      #set par(justify: false, leading: 0.43em)
      #set text(hyphenate: false)
      // Question Header
      #block(
        width: 100%,
        fill: if is-unbound { c-red-soft } else { c-tint },
        stroke: (bottom: 0.5pt + (if is-unbound { c-red-border } else { c-rule })),
        inset: (x: 9pt, y: 5pt),
      )[
        #grid(
          columns: (auto, 1fr, auto),
          column-gutter: 7pt,
          align: (center + top, left + top, right + top),
          pad(top: 2pt, box(width: 8pt, height: 8pt, align(center + horizon, rotate(45deg, rect(width: 5.2pt, height: 5.2pt, fill: if is-unbound { c-red } else { c-navy }))))),
          [
            #text(font: f-sans, size: 8.1pt, weight: "bold", fill: if is-unbound { c-red } else { c-navy }, g-title)
            #if g-question != "" [
              #v(1.8pt, weak: true)
              #text(font: f-serif, size: 8.6pt, style: "italic", fill: c-ink, g-question)
            ]
          ],
          stack(
            dir: ltr,
            spacing: 4pt,
            if is-unbound { unbound-pill(size: 6.2pt) },
            clause-pill(g-cid),
          ),
        )
      ]

      // Subpixel-exact orthogonal branch connector (50% stem -> 25% & 75% drops with arrowheads)
      #block(width: 100%, inset: (x: 8pt, bottom: 5.5pt))[
        #grid(
          columns: (1fr, 1fr, 1fr, 1fr),
          rows: (3.5pt, 4pt),
          [], grid.cell(stroke: (right: 0.9pt + c-navy))[], [], [],
          [],
          grid.cell(stroke: (top: 0.9pt + c-navy, left: 0.9pt + c-navy))[],
          grid.cell(stroke: (top: 0.9pt + c-navy, right: 0.9pt + c-navy))[],
          [],
        )
        #grid(
          columns: (1fr, 1fr),
          column-gutter: 0pt,
          align: center,
          move(dy: -2.4pt, text(font: f-sans, size: 6.5pt, fill: c-navy, "▼")),
          move(dy: -2.4pt, text(font: f-sans, size: 6.5pt, fill: c-navy, "▼")),
        )
        #v(-2.5pt)
        // Two-branch cards (OUI / NON) — equal-height grid cells
        #grid(
          columns: (1fr, 1fr),
          column-gutter: 8pt,
          grid.cell(
            fill: c-navy-soft,
            stroke: (left: 2.4pt + c-navy, top: 0.4pt + c-navy-border, right: 0.4pt + c-navy-border, bottom: 0.4pt + c-navy-border),
            inset: (x: 7.5pt, y: 4.8pt),
          )[
            #pill("OUI", fg: c-white, bg: c-navy, bd: c-navy, size: 6.4pt)
            #h(4pt)
            #text(font: f-sans, size: 7.8pt, fill: c-ink, g-true)
          ],
          grid.cell(
            fill: c-tint,
            stroke: (left: 2.4pt + c-muted, top: 0.4pt + c-rule, right: 0.4pt + c-rule, bottom: 0.4pt + c-rule),
            inset: (x: 7.5pt, y: 4.8pt),
          )[
            #pill("NON", fg: c-white, bg: c-muted, bd: c-muted, size: 6.4pt)
            #h(4pt)
            #text(font: f-sans, size: 7.8pt, fill: c-ink, g-false)
          ],
        )

        // Silence Rule & Exception Callout Strip
        #let has-silence = g-silence != ""
        #let has-exc = g-exc != ""
        #if has-silence or has-exc [
          #v(4.5pt)
          #grid(
            columns: if has-silence and has-exc { (1fr, 1fr) } else { (1fr,) },
            column-gutter: 8pt,
            ..if has-silence {
              (
                grid.cell(
                  fill: c-amber-soft,
                  stroke: (left: 2pt + c-amber, top: 0.4pt + c-amber-border, right: 0.4pt + c-amber-border, bottom: 0.4pt + c-amber-border),
                  inset: (x: 7pt, y: 3.8pt),
                )[
                  #text(font: f-sans, size: 6.4pt, weight: "bold", fill: c-amber, tracking: 0.06em, upper("Silence / Forme\u{202F}: "))
                  #text(font: f-sans, size: 7.4pt, fill: c-ink, g-silence)
                ],
              )
            } else { () },
            ..if has-exc {
              (
                grid.cell(
                  fill: c-red-soft,
                  stroke: (left: 2pt + c-red, top: 0.4pt + c-red-border, right: 0.4pt + c-red-border, bottom: 0.4pt + c-red-border),
                  inset: (x: 7pt, y: 3.8pt),
                )[
                  #text(font: f-sans, size: 6.4pt, weight: "bold", fill: c-red, tracking: 0.06em, upper("Exception / Impératif\u{202F}: "))
                  #text(font: f-sans, size: 7.4pt, fill: c-ink, g-exc)
                ],
              )
            } else { () },
          )
        ]
      ]
    ]
    if idx < decision-gates.len() - 1 { v(6pt) }
  }
  // Only break to Page 2 when decision_gates actually rendered AND something follows
  #if has-ops or has-sections or statutes.len() > 0 or unresolved.len() > 0 [
    #pagebreak(weak: true)
  ]
] else [
  // When decision_gates is empty, flow cleanly without leaving Page 1 half-blank
  #v(4pt)
]

// ============================================================================
// OPERATIONAL BANDS — TIMELINE, OBLIGATIONS MATRIX & VIGILANCE
// ============================================================================
#if has-ops [
  #section-marker("Chronologie, obligations & risques")

  // 1. Visual Chronological Timeline
  #if has-time [
    #let n-unresolved-dates = time-terms.filter(t => not bool-at(t, "resolved", default: true) or str-at(t, "state") == "unresolved").len()
    #let n-unbound-dates = time-terms.filter(t => str-at(t, "state") == "unbound").len()
    #let time-note = if n-unresolved-dates == 0 and n-unbound-dates == 0 {
      str(time-terms.len()) + (if time-terms.len() == 1 { " échéance vérifiée" } else { " échéances vérifiées" })
    } else {
      str(time-terms.len()) + (if time-terms.len() == 1 { " échéance" } else { " échéances" }) + (if n-unresolved-dates > 0 { " · " + str(n-unresolved-dates) + " à préciser" } else { "" }) + (if n-unbound-dates > 0 { " · " + str(n-unbound-dates) + " non liée(s)" } else { "" })
    }

    #section-heading(
      fmt-num(idx-time) + " · Calendrier & jalons",
      "Chronologie des délais contractuels",
      right-note: time-note,
    )

    #let per-row = 3
    #let n-rows = calc.ceil(time-terms.len() / per-row)

    #for r in range(n-rows) {
      let start = r * per-row
      let end = calc.min(start + per-row, time-terms.len())
      let row-items = time-terms.slice(start, end)
      let count = row-items.len()

      let track-cells = ()
      let card-cells = ()
      for i in range(per-row) {
        if i > 0 {
          track-cells.push(
            if i < count {
              align(horizon, line(length: 100%, stroke: 1.1pt + c-navy-border))
            } else { [] }
          )
          card-cells.push([])
        }
        if i < count {
          let t = row-items.at(i)
          let t-state = str-at(t, "state", default: "verified_contract")
          let is-resolved = bool-at(t, "resolved", default: true) and t-state != "unresolved"
          let is-unbound = t-state == "unbound"
          let acc = if not is-resolved { c-amber } else if is-unbound { c-red } else { time-accent(str-at(t, "kind", default: "deadline")) }
          let global-idx = start + i
          let has-left = i > 0
          let has-right = i < count - 1
          let t-trigger = fr-at(t, "trigger_event")
          let t-note = fr-at(t, "note")
          let t-cid = str-at(t, "clause_id")

          track-cells.push(
            grid(
              columns: (1fr, auto, 1fr),
              align: horizon,
              if has-left { line(length: 100%, stroke: 1.1pt + c-navy-border) } else { [] },
              box(
                width: 15pt,
                height: 15pt,
                radius: 7.5pt,
                fill: if not is-resolved { c-amber-soft } else { c-white },
                stroke: if not is-resolved {
                  (paint: c-amber, thickness: 1.5pt, dash: (2.4pt, 1.5pt))
                } else {
                  1.6pt + acc
                },
                align(center + horizon, text(font: f-sans, size: 6.8pt, weight: "bold", fill: acc, str(global-idx + 1))),
              ),
              if has-right { line(length: 100%, stroke: 1.1pt + c-navy-border) } else { [] },
            )
          )

          let card-stroke = if not is-resolved {
            (
              top: (paint: c-amber, thickness: 1.8pt, dash: (3.2pt, 2pt)),
              left: (paint: c-amber-border, thickness: 0.7pt, dash: (3.2pt, 2pt)),
              right: (paint: c-amber-border, thickness: 0.7pt, dash: (3.2pt, 2pt)),
              bottom: (paint: c-amber-border, thickness: 0.7pt, dash: (3.2pt, 2pt)),
            )
          } else if is-unbound {
            (top: 1.8pt + c-red, left: 0.5pt + c-red-border, right: 0.5pt + c-red-border, bottom: 0.5pt + c-red-border)
          } else {
            (top: 1.8pt + acc, left: 0.5pt + c-rule, right: 0.5pt + c-rule, bottom: 0.5pt + c-rule)
          }

          card-cells.push(
            grid.cell(
              fill: if not is-resolved { c-amber-soft } else if is-unbound { c-red-soft } else { c-tint },
              stroke: card-stroke,
              inset: (x: 7pt, y: 5.5pt),
            )[
              #grid(
                columns: (1fr, auto),
                column-gutter: 4pt,
                align: (left + horizon, right + horizon),
                text(font: f-sans, size: 9pt, weight: "bold", fill: acc, fr-at(t, "value_display", default: "À déterminer")),
                clause-pill(t-cid, size: 6.4pt),
              )
              #v(2.5pt, weak: true)
              #text(font: f-sans, size: 8pt, weight: "semibold", fill: c-ink, fr-at(t, "label"))
              #if (not is-resolved) or is-unbound [
                #v(2.5pt, weak: true)
                #if not is-resolved { unresolved-date-pill(size: 6.1pt, wrap: true) }
                #if (not is-resolved) and is-unbound { v(2pt, weak: true) }
                #if is-unbound { unbound-pill(size: 6.1pt, wrap: true) }
              ]
              #if t-trigger != "" [
                #v(2pt, weak: true)
                #text(font: f-sans, size: 7pt, fill: c-muted, [Déclencheur\u{202F}: #t-trigger])
              ]
              #if t-note != "" [
                #v(1.5pt, weak: true)
                #text(font: f-serif, size: 7.3pt, style: "italic", fill: c-subtle, t-note)
              ]
            ]
          )
        } else {
          track-cells.push([])
          card-cells.push([])
        }
      }

      block(width: 100%, breakable: false)[
        #set par(justify: false, leading: 0.4em)
        #set text(hyphenate: false)
        #grid(
          columns: (1fr, 7pt, 1fr, 7pt, 1fr),
          rows: (auto, 3.5pt, auto),
          column-gutter: 0pt,
          row-gutter: 0pt,
          ..track-cells,
          [], [], [], [], [],
          ..card-cells,
        )
      ]
      if r < n-rows - 1 { v(7pt) }
    }
    #v(11pt)
  ]

  // 2. Obligations Matrix Table
  #if has-ob [
    #let primary-role = if parties.len() > 0 { str-at(parties.first(), "role") } else { "Mandant" }
    #section-heading(
      fmt-num(idx-ob) + " · Matrice des engagements",
      "Répartition des obligations clés",
      right-note: str(obligations.len()) + (if obligations.len() == 1 { " engagement majeur" } else { " engagements majeurs" }),
    )

    #set par(justify: false, leading: 0.42em)
    #set text(hyphenate: false)
    #table(
      columns: (14%, 30%, 18%, 22%, 16%),
      inset: (x: 5pt, y: 5pt),
      align: (left + top, left + top, left + top, left + top, left + top),
      stroke: (x, y) => (
        top: if y == 0 { 1.2pt + c-navy } else { none },
        bottom: if y == 0 { 0.8pt + c-navy } else { 0.5pt + c-rule },
      ),
      fill: (x, y) => if y == 0 { c-tint } else if calc.odd(y) { c-white } else { rgb("#FAFBFD") },
      table.header(
        text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.06em, upper("Acteur")),
        text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.06em, upper("Obligation")),
        text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.06em, upper("Échéance")),
        text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.06em, upper("Sanction / Effet")),
        text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.06em, upper("Sources")),
      ),
      ..obligations.map(ob => {
        let actor = fr-at(ob, "actor", default: "Partie")
        let is-primary = actor == primary-role or actor == "Mandant"
        let ob-state = str-at(ob, "state", default: "verified_contract")
        let is-unbound = ob-state == "unbound"
        let sts = dict-list-at(ob, "statutes")
        let ob-cid = str-at(ob, "clause_id")
        let src-items = ()
        if is-unbound {
          src-items.push(unbound-pill(size: 6.1pt, wrap: true))
        }
        if clause-label(ob-cid) != "" {
          src-items.push(clause-pill(ob-cid, size: 6.4pt, wrap: true))
        }
        for s in sts {
          src-items.push(statute-pill(s, size: 6.3pt, wrap: true))
        }

        (
          pill(
            actor,
            fg: if is-primary { c-navy } else { c-ink },
            bg: if is-primary { c-navy-soft } else { c-tint },
            bd: if is-primary { c-navy-border } else { c-rule },
            size: 6.8pt,
            wrap: true,
          ),
          [
            #text(font: f-sans, size: 7.9pt, weight: "semibold", fill: c-ink, fr-at(ob, "topic"))
            #if str-at(ob, "action") != "" [
              #v(1.5pt, weak: true)
              #text(font: f-serif, size: 8pt, fill: c-muted, fr-at(ob, "action"))
            ]
          ],
          text(font: f-sans, size: 7.6pt, fill: c-ink, fr-at(ob, "deadline", default: "—")),
          text(font: f-sans, size: 7.5pt, fill: c-muted, fr-at(ob, "remedy_on_breach", default: "—")),
          if src-items.len() > 0 {
            stack(dir: ttb, spacing: 3pt, ..src-items)
          } else {
            text(font: f-sans, size: 7.5pt, fill: c-subtle, "—")
          },
        )
      }).flatten()
    )
    #v(11pt)
  ]

  // 3. Vigilance / Risks Cards
  #if has-risks [
    #section-heading(
      fmt-num(idx-risks) + " · Points de vigilance",
      "Risques juridiques & opérationnels prioritaires",
      right-note: "Classement par sévérité",
    )

    #let rk-rows = calc.ceil(risks.len() / 2)
    #for r in range(rk-rows) {
      let start = r * 2
      let end = calc.min(start + 2, risks.len())
      let row-rks = risks.slice(start, end)
      block(width: 100%, breakable: false, above: 0pt, below: if r < rk-rows - 1 { 7pt } else { 0pt })[
        #grid(
          columns: (1fr, 1fr),
          column-gutter: 8pt,
          align: top,
          ..row-rks.map(rk => {
            let sm = severity-meta(str-at(rk, "severity", default: "medium"))
            let rk-dl = fr-at(rk, "deadline")
            let rk-cid = str-at(rk, "clause_id")
            let rk-detail = fr-at(rk, "detail")
            let short-dl = rk-dl != "" and rk-dl.clusters().len() <= 20
            grid.cell(
              fill: c-white,
              stroke: (left: 2.8pt + sm.fg, top: 0.5pt + c-rule, right: 0.5pt + c-rule, bottom: 0.5pt + c-rule),
              inset: (x: 8pt, y: 6pt),
            )[
              #set par(justify: false, leading: 0.42em)
              #set text(hyphenate: false)
              #grid(
                columns: (1fr, auto),
                column-gutter: 5pt,
                align: (left + horizon, right + horizon),
                pill(sm.label, fg: sm.fg, bg: sm.bg, bd: sm.bd, size: 6.4pt),
                stack(
                  dir: ltr,
                  spacing: 4pt,
                  if short-dl {
                    pill(rk-dl, fg: c-amber, bg: c-amber-soft, bd: c-amber-border, size: 6.5pt)
                  },
                  clause-pill(rk-cid),
                ),
              )
              #if rk-dl != "" and not short-dl [
                #v(2.5pt, weak: true)
                #pill(rk-dl, fg: c-amber, bg: c-amber-soft, bd: c-amber-border, size: 6.4pt, wrap: true)
              ]
              #v(3.5pt, weak: true)
              #text(font: f-sans, size: 8.6pt, weight: "bold", fill: c-ink, fr-at(rk, "label"))
              #if rk-detail != "" [
                #v(2pt, weak: true)
                #text(font: f-serif, size: 8.3pt, fill: c-muted, rk-detail)
              ]
            ]
          }),
          ..if row-rks.len() == 1 { ([],) } else { () },
        )
      ]
    }
    #v(10pt)
  ]
]

// ============================================================================
// CLAUSE-BY-CLAUSE BRIEF GROUPED BY CHAPTER (2 to 30+ sections, arbitrary chapters)
// ============================================================================
#if has-sections [
  // Only force a clean pagebreak before sections if Page 1+2 already carried gates + ops
  #if has-gates and has-ops [
    #pagebreak(weak: true)
  ]
  #section-marker("Analyse clause par clause")

  #section-heading(
    fmt-num(idx-sections) + " · Analyse détaillée",
    "Synthèse clause par clause",
    right-note: str(sections.len()) + (if sections.len() == 1 { " section" } else { " sections · regroupées par chapitre" }),
  )

  // Group sections by chapter preserving appearance order
  #let chapters = ()
  #for s in sections {
    let ch = str-at(s, "chapter", default: "Analyse contractuelle")
    if not chapters.contains(ch) {
      chapters.push(ch)
    }
  }

  #let render-chapter-header(ch-name, is-first) = block(
    width: 100%,
    sticky: true,
    breakable: false,
    above: if is-first { 2pt } else { 6pt },
    below: 4pt,
  )[
    #set par(justify: false)
    #set text(hyphenate: false)
    #grid(
      columns: (auto, 1fr),
      column-gutter: 8pt,
      align: horizon,
      block(
        width: auto,
        fill: c-navy,
        radius: 2pt,
        inset: (x: 7pt, y: 2.8pt),
        text(font: f-sans, size: 7.4pt, weight: "bold", fill: c-white, tracking: 0.08em, upper(fr(ch-name))),
      ),
      line(length: 100%, stroke: 0.75pt + c-navy-border),
    )
  ]

  #let render-section-card(sec, sec-idx) = {
    let raw-num = sec.at("number", default: none)
    let sec-num-lbl = if type(raw-num) == int or type(raw-num) == float {
      fmt-num(int(raw-num))
    } else {
      let ns = str-at(sec, "number")
      if ns != "" { ns } else { fmt-num(sec-idx + 1) }
    }
    let sec-title = fr-at(sec, "title", default: "Section " + sec-num-lbl)
    let sec-summary = fr-at(sec, "summary")
    let kps = list-at(sec, "key_points").map(k => fr(clean-text(k))).filter(k => k != "")
    let unbound = list-at(sec, "unbound_notes").map(u => fr(clean-text(u))).filter(u => u != "")

    let cids = list-at(sec, "clause_ids").map(c => clean-text(c)).filter(c => clause-label(c) != "")
    let sts = dict-list-at(sec, "statutes")
    let has-unverified-st = sts.any(st => str-at(st, "state") != "verified_statute")
    let pill-items = (
      ..cids.map(cid => clause-pill(cid)),
      ..sts.map(st => statute-pill(st)),
    )
    let inline-pills = pill-items.len() <= 3 and not has-unverified-st
    let is-tall-card = sec-summary.clusters().len() > 850 or kps.len() > 7 or unbound.len() > 4

    block(
      width: 100%,
      breakable: is-tall-card,
      above: 0pt,
      below: 5pt,
      fill: c-white,
      stroke: 0.55pt + c-rule,
      radius: 3pt,
      inset: (x: 10pt, y: 5.6pt),
    )[
      // Section header: number badge + title (+ inline pills when <= 3, else wrapped pill row)
      #block(width: 100%, sticky: true, breakable: false)[
        #set par(justify: false, leading: 0.42em)
        #set text(hyphenate: false)
        #if inline-pills and pill-items.len() > 0 [
          #grid(
            columns: (auto, 1fr, auto),
            column-gutter: 7pt,
            align: (left + horizon, left + horizon, right + horizon),
            box(
              fill: c-navy-soft,
              stroke: 0.5pt + c-navy-border,
              radius: 2pt,
              inset: (x: 5pt, y: 2pt),
              text(font: f-sans, size: 7.5pt, weight: "bold", fill: c-navy, sec-num-lbl),
            ),
            text(font: f-serif, size: 10.8pt, weight: "bold", fill: c-ink, sec-title),
            stack(dir: ltr, spacing: 3.5pt, ..pill-items),
          )
        ] else [
          #grid(
            columns: (auto, 1fr),
            column-gutter: 7pt,
            align: (left + horizon, left + horizon),
            box(
              fill: c-navy-soft,
              stroke: 0.5pt + c-navy-border,
              radius: 2pt,
              inset: (x: 5pt, y: 2pt),
              text(font: f-sans, size: 7.5pt, weight: "bold", fill: c-navy, sec-num-lbl),
            ),
            text(font: f-serif, size: 10.8pt, weight: "bold", fill: c-ink, sec-title),
          )
          #if pill-items.len() > 0 [
            #v(4pt, weak: true)
            #set par(leading: 0.55em)
            #for (p-idx, p) in pill-items.enumerate() {
              p
              if p-idx < pill-items.len() - 1 [ ]
            }
          ]
        ]
        #v(5pt, weak: true)
        #line(length: 100%, stroke: 0.45pt + c-rule)
      ]
      #v(5.5pt, weak: true)

      // Body: 2-column summary + "À retenir" sidebar if key_points exist, else full-width
      #let summary-col = [
        #if sec-summary != "" [
          #set par(justify: true, leading: 0.52em)
          #text(font: f-serif, size: 9.4pt, fill: c-ink, sec-summary)
        ]
        #if unbound.len() > 0 [
          #if sec-summary != "" [ #v(5pt) ]
          #block(
            width: 100%,
            breakable: false,
            fill: c-amber-soft,
            stroke: (left: 2pt + c-amber),
            inset: (x: 6pt, y: 4pt),
          )[
            #set par(justify: false, leading: 0.42em)
            #set text(hyphenate: false)
            #text(font: f-sans, size: 7pt, weight: "bold", fill: c-amber, upper("Notes non liées\u{202F}: "))
            #text(font: f-sans, size: 7.5pt, fill: c-ink, unbound.join(" · "))
          ]
        ]
      ]

      #if kps.len() > 0 [
        #grid(
          columns: (1.52fr, 1fr),
          column-gutter: 11pt,
          align: top,
          summary-col,
          block(
            width: 100%,
            fill: c-tint,
            stroke: (left: 2pt + c-navy, top: 0.4pt + c-rule, right: 0.4pt + c-rule, bottom: 0.4pt + c-rule),
            radius: (right: 2.5pt),
            inset: (x: 8pt, y: 6pt),
          )[
            #set par(justify: false, leading: 0.44em)
            #set text(hyphenate: false)
            #text(font: f-sans, size: 6.8pt, weight: "bold", fill: c-navy, tracking: 0.09em, upper("À retenir"))
            #v(3.5pt, weak: true)
            #for kp in kps [
              #grid(
                columns: (8pt, 1fr),
                align: top,
                text(font: f-sans, size: 7.9pt, weight: "bold", fill: c-navy, "–"),
                text(font: f-sans, size: 7.9pt, fill: c-ink, kp),
              )
              #v(2.2pt, weak: true)
            ]
          ],
        )
      ] else [
        #summary-col
      ]
    ]
  }

  #let running-idx = 0
  #for (c-idx, ch) in chapters.enumerate() {
    let ch-sections = sections.filter(s => str-at(s, "chapter", default: "Analyse contractuelle") == ch)
    if ch-sections.len() > 0 [
      #render-chapter-header(ch, c-idx == 0)
      #for sec in ch-sections {
        render-section-card(sec, running-idx)
        running-idx += 1
      }
    ]
  }
]

// ============================================================================
// LEGAL REFERENCES (VERIFIED / CITED_UNVERIFIED / EMPTY), WARNINGS & COLOPHON
// ============================================================================
#v(4pt)
#section-marker(if statutes.len() > 0 { "Bases légales & audit" } else { "Cadre juridique & audit" })

#let has-verified-statute = statutes.any(st => str-at(st, "state") == "verified_statute")
#let statutes-kicker = if doc-jurisdiction == "CH" and statutes.len() > 0 {
  fmt-num(idx-statutes) + " · Référentiel légal suisse"
} else {
  fmt-num(idx-statutes) + " · Référentiel légal"
}
#let statutes-title = if statutes.len() == 0 {
  "Cadre légal & sources externes"
} else if has-verified-statute and doc-jurisdiction == "CH" {
  "Articles vérifiés sur Fedlex"
} else if has-verified-statute {
  "Sources légales rattachées"
} else {
  "Articles cités (non vérifiés Fedlex)"
}
#let statutes-right = if is-contract-only {
  "Mode CONTRACT_ONLY"
} else {
  str-at(audit, "corpus_version", default: if doc-jurisdiction == "CH" { "Fedlex CH" } else { doc-jurisdiction })
}

#section-heading(statutes-kicker, statutes-title, right-note: statutes-right)

#if statutes.len() > 0 [
  #let st-rows = calc.ceil(statutes.len() / 2)
  #for r in range(st-rows) {
    let start = r * 2
    let end = calc.min(start + 2, statutes.len())
    let row-sts = statutes.slice(start, end)
    block(width: 100%, breakable: false, above: 0pt, below: if r < st-rows - 1 { 7pt } else { 0pt })[
      #grid(
        columns: (1fr, 1fr),
        column-gutter: 8pt,
        align: top,
        ..row-sts.map(st => {
          let st-state = str-at(st, "state")
          let verified = st-state == "verified_statute"
          let st-url = str-at(st, "official_url")
          let st-vdate = str-at(st, "version_date")
          let st-code = fr-at(st, "code")
          let st-quote = fr-at(st, "quote")
          let card-stroke = if verified {
            (left: 2.4pt + c-green, top: 0.5pt + c-rule, right: 0.5pt + c-rule, bottom: 0.5pt + c-rule)
          } else {
            (
              left: (paint: c-amber, thickness: 2.4pt, dash: (3.2pt, 2pt)),
              top: (paint: c-amber-border, thickness: 0.6pt, dash: (3.2pt, 2pt)),
              right: (paint: c-amber-border, thickness: 0.6pt, dash: (3.2pt, 2pt)),
              bottom: (paint: c-amber-border, thickness: 0.6pt, dash: (3.2pt, 2pt)),
            )
          }
          grid.cell(
            fill: if verified { c-white } else { c-amber-soft },
            stroke: card-stroke,
            inset: (x: 8pt, y: 6pt),
          )[
            #set par(justify: false, leading: 0.44em)
            #grid(
              columns: (1fr, auto),
              column-gutter: 5pt,
              align: (left + horizon, right + horizon),
              text(font: f-sans, size: 8.6pt, weight: "bold", fill: c-ink, hyphenate: false, fr-at(st, "label", default: "Source légale")),
              stack(
                dir: ltr,
                spacing: 4pt,
                if st-vdate != "" {
                  text(font: f-sans, size: 6.8pt, fill: c-subtle, hyphenate: false, "v. " + st-vdate)
                },
                if verified {
                  pill("✓ VÉRIFIÉ", fg: c-green, bg: c-green-soft, bd: c-green-border, size: 6.2pt)
                } else {
                  pill("Non vérifié Fedlex", fg: c-amber, bg: c-amber-soft, bd: c-amber, dash: (2.2pt, 1.4pt), size: 6.2pt)
                },
              ),
            )
            #if st-code != "" [
              #v(1.5pt, weak: true)
              #text(font: f-sans, size: 7.2pt, fill: c-subtle, hyphenate: false, st-code)
            ]
            #if st-quote != "" [
              #v(3pt, weak: true)
              #text(font: f-serif, size: 8.1pt, style: "italic", fill: c-muted, "«\u{202F}" + st-quote + "\u{202F}»")
            ]
            #if st-url != "" [
              #v(3.5pt, weak: true)
              #link(
                st-url,
                text(
                  font: f-sans,
                  size: 7.1pt,
                  weight: "semibold",
                  fill: c-navy,
                  hyphenate: false,
                  if lower(st-url).contains("fedlex") { "Consulter sur Fedlex ↗" } else { "Consulter la source ↗" },
                ),
              )
            ]
          ]
        }),
        ..if row-sts.len() == 1 { ([],) } else { () },
      )
    ]
  }
] else [
  #block(
    width: 100%,
    breakable: false,
    fill: c-tint,
    stroke: (left: 2.4pt + c-subtle, top: 0.5pt + c-rule, right: 0.5pt + c-rule, bottom: 0.5pt + c-rule),
    radius: (right: 2.5pt),
    inset: (x: 10pt, y: 6pt),
  )[
    #set par(justify: false, leading: 0.45em)
    #set text(hyphenate: false)
    #text(
      font: f-sans,
      size: 8.3pt,
      weight: "medium",
      fill: c-muted,
      if is-contract-only {
        "Analyse strictement contractuelle — aucune source légale externe injectée"
      } else {
        "Aucune base légale externe rattachée"
      },
    )
  ]
]

// Unresolved Notes / Warnings
#if unresolved.len() > 0 [
  #v(7pt)
  #block(
    width: 100%,
    breakable: unresolved.len() > 8,
    fill: c-amber-soft,
    stroke: (left: 2.8pt + c-amber, top: 0.5pt + c-amber-border, right: 0.5pt + c-amber-border, bottom: 0.5pt + c-amber-border),
    radius: (right: 3pt),
    inset: (x: 10pt, y: 6pt),
  )[
    #set par(justify: false, leading: 0.48em)
    #set text(hyphenate: false)
    #block(sticky: true, breakable: false)[
      #text(font: f-sans, size: 7.2pt, weight: "bold", fill: c-amber, tracking: 0.09em, upper("Points à vérifier & avertissements"))
    ]
    #v(4pt, weak: true)
    #for note in unresolved [
      #block(width: 100%, breakable: false, above: 0pt, below: 2.5pt)[
        #grid(
          columns: (11pt, 1fr),
          align: top,
          text(font: f-serif, size: 8.8pt, weight: "bold", fill: c-amber, "—"),
          text(font: f-serif, size: 8.8pt, fill: c-ink, fr(note)),
        )
      ]
    ]
  ]
]

// Audit & Determinism Colophon
#v(6pt)
#block(
  width: 100%,
  breakable: false,
  fill: c-tint,
  stroke: (top: 1.4pt + c-navy, left: 0.5pt + c-rule, right: 0.5pt + c-rule, bottom: 0.5pt + c-rule),
  radius: (bottom: 3pt),
  inset: (x: 10pt, y: 5.8pt),
)[
  #set par(justify: false, leading: 0.48em)
  #set text(hyphenate: false)
  #grid(
    columns: (1fr, auto),
    align: (left + horizon, right + horizon),
    text(font: f-sans, size: 7pt, weight: "bold", fill: c-navy, tracking: 0.1em, upper("Colophon d'audit & déterminisme")),
    text(font: f-mono, size: 7pt, fill: c-subtle, "ContractIR v" + str-at(data, "schema_version", default: "2.0.0")),
  )
  #v(5pt, weak: true)
  #line(length: 100%, stroke: 0.45pt + c-rule)
  #v(5.5pt, weak: true)
  #grid(
    columns: (1fr, 0.95fr, 1.35fr, 1.1fr),
    column-gutter: 9pt,
    [
      #text(font: f-sans, size: 6.5pt, weight: "bold", fill: c-subtle, upper("Empreinte source"))
      #v(2pt, weak: true)
      #text(font: f-mono, size: 7.3pt, fill: c-ink, str-at(audit, "document_sha256", default: "—"))
      #if doc-id != "" [
        #v(2pt, weak: true)
        #text(font: f-sans, size: 6.9pt, fill: c-muted, doc-id)
      ]
    ],
    [
      #text(font: f-sans, size: 6.5pt, weight: "bold", fill: c-subtle, upper("Extraction & mode"))
      #v(2pt, weak: true)
      #text(font: f-sans, size: 7.4pt, weight: "semibold", fill: c-ink, str-at(audit, "model", default: "—"))
      #v(2pt, weak: true)
      #text(font: f-sans, size: 6.9pt, fill: c-muted, "Mode\u{202F}: " + str-at(audit, "execution_mode", default: "—"))
    ],
    [
      #text(font: f-sans, size: 6.5pt, weight: "bold", fill: c-subtle, upper("Corpus juridique"))
      #v(2pt, weak: true)
      #text(font: f-sans, size: 7.3pt, fill: c-ink, fr-at(audit, "corpus_version", default: if is-contract-only { "Strictement contractuel" } else { "—" }))
      #v(2pt, weak: true)
      #text(font: f-sans, size: 6.9pt, fill: c-muted, "Juridiction\u{202F}: " + str-at(audit, "jurisdiction", default: doc-jurisdiction))
    ],
    [
      #text(font: f-sans, size: 6.5pt, weight: "bold", fill: c-subtle, upper("Vérification"))
      #v(2pt, weak: true)
      #text(
        font: f-sans,
        size: 7.4pt,
        weight: "semibold",
        fill: if n-verified-claims > 0 or n-verified-statutes > 0 { c-green } else { c-navy },
        str(n-verified-claims) + " faits · " + str(n-verified-statutes) + " statuts",
      )
      #v(2pt, weak: true)
      #text(
        font: f-sans,
        size: 6.9pt,
        fill: if n-unbound > 0 or n-placeholders > 0 { c-amber } else { c-muted },
        str(n-unbound) + " non liés · " + str(n-placeholders) + " placeholders",
      )
    ],
  )
  #v(5.5pt, weak: true)
  #text(
    font: f-sans,
    size: 6.8pt,
    fill: c-subtle,
    "Composé nativement en Typst directement depuis l'IR JSON (zéro échappement intermédiaire, typographie française native, liens Fedlex cliquables).",
  )
]
