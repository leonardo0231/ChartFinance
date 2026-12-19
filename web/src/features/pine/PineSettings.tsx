import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { message } from '../../api'
import { pineSchema } from './PineClient'
import type { PineAttachment, PineField, PineValue, PineValues } from './PineTypes'

function ValueField({ field, name, value }: { field: PineField; name: string; value?: PineValue }) {
  if (field.options?.length)
    return <select name={name} defaultValue={String(value ?? '')}>
      {field.options.map(option => <option key={String(option)} value={String(option)}>
        {String(option).replaceAll('_', ' ')}
      </option>)}
    </select>
  if (field.type === 'bool') return <input type="checkbox" name={name} defaultChecked={value === true}/>
  if (field.type === 'int' || field.type === 'float')
    return <input type="number" name={name} defaultValue={String(value ?? '')}
      min={field.min} max={field.max} step={field.step ?? (field.type === 'int' ? 1 : 'any')} required/>
  return <input name={name} type="text" defaultValue={String(value ?? '')} spellCheck={false}
    placeholder={field.type === 'timeframe' ? 'Auto' : field.type === 'color' ? '#RRGGBBAA' : undefined}
    pattern={field.type === 'color' ? '#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?' : field.type === 'session'
      ? '24x7|[0-9]{4}-[0-9]{4}(,[0-9]{4}-[0-9]{4})*(:[1-7]+)?'
      : field.type === 'timeframe' ? '[0-9]{0,4}[DWM]?': undefined}
    required={field.type === 'color' || field.type === 'session'}/>
}

const fieldName = (bucket: string, field: PineField) => bucket + '.' + field.key

function settingsValues(fields: PineField[], form: FormData, bucket: string) {
  const overrides: PineValues = {}
  for (const field of fields) {
    const raw = String(form.get(fieldName(bucket, field)) ?? '').trim()
    const value = field.type === 'bool' ? raw === 'on' : field.options?.find(option => String(option) === raw) ??
      (field.type === 'int' || field.type === 'float' ? Number(raw) : raw)
    if (value !== field.defaultValue) overrides[field.key] = value
  }
  return overrides
}

export function PineSettings({ attachment, close, save }: {
  attachment: PineAttachment; close: () => void; save: (attachment: PineAttachment) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const formId = 'pine-settings-' + attachment.id
  const query = useQuery({
    queryKey: ['pine-schema', attachment.pine_id],
    queryFn: ({ signal }) => pineSchema(attachment.pine_id, signal),
    staleTime: Infinity,
  })
  useEffect(() => { dialog.current?.showModal() }, [])

  return <dialog ref={dialog} className="status-modal pine-settings" aria-labelledby={formId}
    onCancel={event => { event.preventDefault(); close() }}
    onClick={event => { if (event.target === event.currentTarget) close() }}>
    <div className="section-heading">
      <h2 id={formId}>{attachment.title} settings</h2>
      <button className="icon-button" aria-label="Close indicator settings" onClick={close}><X size={17}/></button>
    </div>
    {query.isError && <p role="alert" className="pine-settings-message">{message(query.error)}</p>}
    {query.isPending && <p role="status" className="pine-settings-message">Loading indicator settings...</p>}
    {query.data && <form onSubmit={event => {
      event.preventDefault()
      const form = new FormData(event.currentTarget)
      const spec = query.data
      save({ ...attachment, parameters: settingsValues(spec.inputs, form, 'inputs'),
        properties: settingsValues(spec.properties, form, 'properties') })
    }}>
      <div className="pine-settings-fields">
        {(['inputs', 'properties'] as const).map(bucket => {
          const values = bucket === 'inputs' ? attachment.parameters : attachment.properties
          const groups = new Map<string, PineField[]>()
          for (const field of query.data[bucket]) {
            const title = field.group ?? 'Inputs'
            if (!groups.has(title)) groups.set(title, [])
            groups.get(title)!.push(field)
          }
          return [...groups].map(([title, fields]) => <fieldset key={title}>
            <legend>{title}</legend>
            {fields.map(field => <label key={field.key}>{field.title}
              <ValueField field={field} name={fieldName(bucket, field)} value={values?.[field.key] ?? field.defaultValue}/>
            </label>)}
          </fieldset>)
        })}
      </div>
      <div className="pine-settings-actions">
        <button className="button" type="button" onClick={() => save({ ...attachment, parameters: undefined, properties: undefined })}>
          Reset defaults
        </button>
        <button className="button primary" type="submit">Apply settings</button>
      </div>
    </form>}
  </dialog>
}
