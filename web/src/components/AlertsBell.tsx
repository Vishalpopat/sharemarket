import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { Bell } from 'lucide-react'
import { api, fmt } from '../api'

function getNum(key: string): number {
  try {
    return Number(localStorage.getItem(key) || 0)
  } catch {
    return 0
  }
}
function setNum(key: string, v: number) {
  try {
    localStorage.setItem(key, String(v))
  } catch {
    /* storage unavailable */
  }
}

/** Header bell: unread count, recent alerts, and desktop notifications for new ones. */
export function AlertsBell() {
  const q = useQuery({ queryKey: ['alerts'], queryFn: () => api.alerts(0), refetchInterval: 30000 })
  const [open, setOpen] = useState(false)
  const [seen, setSeen] = useState(() => getNum('alerts.seen'))
  const notified = useRef(getNum('alerts.notified'))
  const boxRef = useRef<HTMLDivElement>(null)
  const alerts = q.data?.alerts ?? []
  const unread = alerts.filter((a) => a.id > seen).length
  const canNotify = typeof Notification !== 'undefined'
  const [perm, setPerm] = useState(canNotify ? Notification.permission : 'denied')

  // Desktop notifications for alerts newer than the last one notified (first load only sets the baseline).
  useEffect(() => {
    if (!alerts.length) return
    const newest = Math.max(...alerts.map((a) => a.id))
    if (notified.current === 0) {
      notified.current = newest
      setNum('alerts.notified', newest)
      return
    }
    if (canNotify && perm === 'granted') {
      alerts
        .filter((a) => a.id > notified.current)
        .reverse()
        .forEach((a) => new Notification(a.title, { body: a.body, tag: `alert-${a.id}` }))
    }
    if (newest > notified.current) {
      notified.current = newest
      setNum('alerts.notified', newest)
    }
  }, [alerts, perm, canNotify])

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  const toggle = () => {
    setOpen((o) => !o)
    if (alerts.length) {
      const newest = Math.max(...alerts.map((a) => a.id))
      setSeen(newest)
      setNum('alerts.seen', newest)
    }
  }

  return (
    <div ref={boxRef} className="relative">
      <button onClick={toggle} className="relative rounded-lg p-1.5 text-muted hover:bg-panel-2 hover:text-text" aria-label="Alerts">
        <Bell size={16} />
        {unread > 0 && (
          <span className="num absolute -right-1 -top-1 rounded-full bg-down px-1 text-[10px] text-white">{unread}</span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-30 mt-2 w-96 max-w-[90vw] rounded-lg border border-line bg-panel shadow-xl">
          <div className="flex items-center justify-between border-b border-line px-3 py-2 text-xs">
            <span className="font-semibold">Alerts</span>
            <span className="text-muted">Telegram: {q.data?.telegram ? 'on' : 'off'}</span>
          </div>
          {canNotify && perm !== 'granted' && (
            <button
              onClick={() => Notification.requestPermission().then(setPerm)}
              className="w-full border-b border-line px-3 py-2 text-left text-xs text-accent hover:bg-panel-2"
            >
              {perm === 'denied' ? 'Desktop notifications are blocked in this browser' : 'Enable desktop notifications'}
            </button>
          )}
          <div className="max-h-96 overflow-y-auto">
            {alerts.length === 0 && <div className="px-3 py-4 text-xs text-muted">No alerts yet.</div>}
            {alerts.map((a) => (
              <Link
                key={a.id}
                to={a.link || '/'}
                onClick={() => setOpen(false)}
                className="block border-b border-line/50 px-3 py-2 hover:bg-panel-2"
              >
                <div className={clsx('text-xs font-medium', a.level === 'warn' ? 'text-warn' : a.level === 'good' ? 'text-up' : 'text-text')}>
                  {a.title}
                </div>
                <div className="text-[11px] text-muted">{a.body}</div>
                <div className="text-[10px] text-muted">{fmt.time(a.created_at)}</div>
              </Link>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
