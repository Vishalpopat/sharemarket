import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { Search, X } from 'lucide-react'
import { api, type SymbolHit } from '../api'

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return v
}

/** Symbol input with NSE autocomplete (symbol or company name).
 *  List mode (values + onChange): chosen symbols are kept as removable chips.
 *  Single mode (onPick): each choice is handed to onPick and the box clears. */
export function SymbolPicker({ label, values = [], onChange, onPick, placeholder = 'Type symbol or company, e.g. FED' }: {
  label?: string
  values?: string[]
  onChange?: (v: string[]) => void
  onPick?: (symbol: string) => void
  placeholder?: string
}) {
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const boxRef = useRef<HTMLDivElement>(null)
  const q = useDebounced(text.trim(), 150)

  const results = useQuery({
    queryKey: ['symbol-search', q],
    queryFn: () => api.search(q),
    enabled: q.length >= 1,
    staleTime: 600_000,
  })
  const hits: SymbolHit[] = (results.data?.results ?? []).filter((h) => !values.includes(h.symbol))

  useEffect(() => setActive(0), [q])
  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  const add = (syms: string[]) => {
    const clean = syms.map((s) => s.trim().toUpperCase()).filter(Boolean)
    if (onPick) {
      if (clean.length) onPick(clean[0])
    } else if (clean.length && onChange) {
      onChange([...new Set([...values, ...clean])])
    }
    setText('')
    setOpen(false)
  }

  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setOpen(true)
      setActive((i) => Math.min(i + 1, Math.max(hits.length - 1, 0)))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((i) => Math.max(i - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      // A pasted list ("A, B C") is added as-is; otherwise take the highlighted suggestion.
      if (/[\s,]/.test(text.trim())) add(text.split(/[\s,]+/))
      else if (open && hits[active]) add([hits[active].symbol])
      else add([text])
    } else if (e.key === 'Escape') {
      setOpen(false)
    }
  }

  const showMenu = open && q.length >= 1 && (hits.length > 0 || results.isFetched)

  return (
    <div>
      {label && <div className="mb-1.5 text-xs text-muted">{label}</div>}
      <div ref={boxRef} className="relative">
        <div className="flex items-center gap-2 rounded-lg border border-line bg-panel-2 px-3 focus-within:border-accent">
          <Search size={14} className="text-muted" />
          <input
            value={text}
            onChange={(e) => {
              setText(e.target.value)
              setOpen(true)
            }}
            onFocus={() => setOpen(true)}
            onKeyDown={onKey}
            placeholder={placeholder}
            className="num w-full bg-transparent py-1.5 text-sm outline-none"
            role="combobox"
            aria-expanded={showMenu}
            aria-autocomplete="list"
          />
        </div>
        {showMenu && (
          <ul role="listbox" className="absolute z-30 mt-1 max-h-72 w-full overflow-y-auto rounded-lg border border-line bg-panel shadow-xl">
            {hits.length === 0 && <li className="px-3 py-2 text-xs text-muted">No NSE symbol matches "{q}". Press Enter to add it anyway.</li>}
            {hits.map((h, i) => (
              <li
                key={h.symbol}
                role="option"
                aria-selected={i === active}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => {
                  e.preventDefault()
                  add([h.symbol])
                }}
                className={clsx('flex cursor-pointer items-center gap-3 px-3 py-1.5 text-sm', i === active && 'bg-panel-2')}
              >
                <span className="num w-28 shrink-0 font-medium">{h.symbol}</span>
                <span className="min-w-0 flex-1 truncate text-xs text-muted">{h.company}</span>
                {h.fno ? (
                  <span className="shrink-0 rounded bg-up/15 px-1.5 py-0.5 text-[10px] text-up">
                    F&O{h.lot_size ? ` · lot ${h.lot_size}` : ''}
                  </span>
                ) : (
                  <span className="shrink-0 rounded bg-panel-2 px-1.5 py-0.5 text-[10px] text-muted" title="No options on this stock">
                    no options
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {!onPick && (
      <div className="mt-2 flex flex-wrap gap-1">
        {values.map((v) => (
          <span key={v} className="num flex items-center gap-1 rounded bg-panel-2 px-1.5 py-0.5 text-[11px]">
            {v}
            <button onClick={() => onChange?.(values.filter((x) => x !== v))} className="text-muted hover:text-down" aria-label={`Remove ${v}`}>
              <X size={11} />
            </button>
          </span>
        ))}
      </div>
      )}
    </div>
  )
}
