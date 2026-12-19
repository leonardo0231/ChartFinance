import type { Attachment } from '../types'
import './market-brief.css'

export type ReportLanguage = 'English' | 'Persian'
export type ChartBriefReport = {
  instrument: string
  timeframe: string
  source: 'fixture' | 'mt5'
  as_of_utc: string
  latest_closed_bar_time: number
  latest_closed_bar_revision: number
  report_language: ReportLanguage
  sections: { market_state: string; evidence: string; what_to_watch: string }
}

type BriefAttachment = { revision_id: string; parameters?: Record<string, unknown> }

const sectionLabels = {
  English: { market_state: 'Market state', evidence: 'Evidence', what_to_watch: 'What to watch' },
  Persian: { market_state: 'وضعیت بازار', evidence: 'شواهد', what_to_watch: 'شرایط قابل پیگیری' },
}
const sectionOrder = ['market_state', 'evidence', 'what_to_watch'] as const
const timeFormat = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'UTC' })

export function utcTime(iso: string) {
  return <time dateTime={iso}>{timeFormat.format(new Date(iso))} UTC</time>
}

export function briefAttachments(attachments: Attachment[]) {
  const selected: BriefAttachment[] = []
  for (const attachment of attachments) {
    if (!('revision_id' in attachment)) continue
    if (attachment.title !== 'Markov Trend Channel' && attachment.title !== 'Markov Support & Resistance') continue
    selected.push({ revision_id: attachment.revision_id, parameters: attachment.parameters })
    if (selected.length === 4) break
  }
  return selected
}

export function BriefSections({ report }: { report: ChartBriefReport }) {
  const language = report.report_language
  return <div className="market-brief-sections" lang={language === 'Persian' ? 'fa' : 'en'} dir={language === 'Persian' ? 'rtl' : 'ltr'}>
    {sectionOrder.map(section => <section key={section}>
      <h3>{sectionLabels[language][section]}</h3><p>{report.sections[section]}</p>
    </section>)}
  </div>
}
