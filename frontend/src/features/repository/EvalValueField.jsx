// 견줄 값 하나(D177) - 배열과 객체도 필드 단위로 고쳐 JSON 원문을 입력하지 않는다. 왼쪽에 값의 종류, 오른쪽에 값이고, 목록과 필드는 그 아래로 한 단 들여 선다.
import { IconPlus, IconX } from '../../components/icons.jsx'
import { Button, IconButton } from '../../components/ui/index.js'
import { VALUE_LABELS, emptyValueField } from '../../lib/evalValue.js'

export default function EvalValueField({ field, onChange, label = 'Expected value' }) {
  const nested = field.type === 'array' || field.type === 'object'
  const named = field.type === 'object'
  const updateItem = (idx, next) => onChange({ ...field, items: field.items.map((item, i) => (i === idx ? next : item)) })
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-2">
      <div className="flex items-start gap-2">
        <select className="input w-32 shrink-0" aria-label={`${label} type`} value={field.type} onChange={(e) => onChange(emptyValueField(e.target.value))}>
          {Object.entries(VALUE_LABELS).map(([type, title]) => <option key={type} value={type}>{title}</option>)}
        </select>
        {field.type === 'string' && <textarea className="input board-line" rows={1} aria-label={label} value={field.value} onChange={(e) => onChange({ ...field, value: e.target.value })} />}
        {field.type === 'number' && <input className="input" inputMode="decimal" aria-label={label} value={field.value} onChange={(e) => onChange({ ...field, value: e.target.value })} />}
        {field.type === 'boolean' && (
          <select className="input" aria-label={label} value={String(field.value)} onChange={(e) => onChange({ ...field, value: e.target.value === 'true' })}>
            <option value="true">True</option><option value="false">False</option>
          </select>
        )}
      </div>
      {nested && (
        <div className="flex flex-col gap-2 pl-4">
          {field.items.map((item, idx) => (
            <div key={idx} className="flex items-start gap-2">
              {named && <input className="input w-32 shrink-0" placeholder="Field" aria-label={`${label} field ${idx + 1}`} value={item.name} onChange={(e) => updateItem(idx, { ...item, name: e.target.value })} />}
              <EvalValueField label={`${label} ${idx + 1}`} field={named ? item.field : item} onChange={(next) => updateItem(idx, named ? { ...item, field: next } : next)} />
              <IconButton label={`Remove ${label} ${idx + 1}`} icon={IconX} onClick={() => onChange({ ...field, items: field.items.filter((_, i) => i !== idx) })} className="mt-0.5" />
            </div>
          ))}
          <div>
            <Button size="sm" icon={IconPlus} className="-ml-1.5"
              onClick={() => onChange({ ...field, items: [...field.items, named ? { name: '', field: emptyValueField('string') } : emptyValueField('string')] })}>{named ? 'Add field' : 'Add value'}</Button>
          </div>
        </div>
      )}
    </div>
  )
}
