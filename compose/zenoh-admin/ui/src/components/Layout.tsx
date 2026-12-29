import {useCallback, useEffect, useRef, useState} from 'react'
import {Link, useNavigate, useRouterState} from '@tanstack/react-router'
import {useAuth} from '@/store/auth'
import {useRoute} from '@/store/route'
import {cn} from '@/lib/utils'
import {apiFetch, errorDetail, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useBranding} from '@/store/branding'
import {useLabels} from '@/store/labels'
import {useAnnouncement} from '@/store/announcement'
import {useMode} from '@/store/mode'
import {useTheme} from '@/store/theme'
import {useNotifications} from '@/store/notifications'
import {PasswordInput} from '@/components/PasswordInput'
import {Button} from '@/components/ui/button'
import {Dialog} from '@/components/ui/dialog'
import {Field, inputClass} from '@/components/ui/field'
import {useDismiss} from '@/hooks/useDismiss'
import {canOpen, modeFor, sidebar} from '@/lib/nav'
import {
    Activity,
    Bell,
    BookOpen,
    Boxes,
    LayoutGrid,
    CircleHelp,
    ExternalLink,
    FileCog,
    GitPullRequestDraft,
    History,
    KeyRound,
    LayoutDashboard,
        LogOut,
    Menu,
    Moon,
    PanelLeftClose,
    PanelLeftOpen,
    Radar,
    Radio,
    ScrollText,
    Settings2,
    ShieldCheck,
    ShieldUser,
    SlidersHorizontal,
    Sun,
    Terminal,
    User,
    Workflow,
    X,
    Rocket, Server
} from 'lucide-react'

// The docs live in the repo; EFDI_DOCS_URL in compose/.env (a build arg) points the links at your own copy.
const DOCS_URL = import.meta.env.VITE_DOCS_URL || 'https://github.com/lk-risb/EFDI-Gateway/tree/main/docs'
const TROUBLESHOOTING_URL = `${DOCS_URL}/11-troubleshooting.md`

const ICONS: Record<string, typeof Bell> = {
  '/': LayoutDashboard, '/topology': Workflow, '/flow': Activity, '/terminal': Radar, '/apps': LayoutGrid,
  '/cluster': Boxes, '/edge-routers': Rocket, '/gateways': Server, '/router-settings': FileCog, '/runtime': SlidersHorizontal, '/admin-users': ShieldUser,
  '/certificates': ShieldCheck, '/publish-builder': Radio, '/changes': GitPullRequestDraft, '/logs': ScrollText, '/shell': Terminal,
  '/audit-log': History,
}

function passwordStrength(p: string): { score: number; label: string; color: string } {
  let score = 0
  if (p.length >= 12) score++
  if (p.length >= 16) score++
  if (/[A-Z]/.test(p)) score++
  if (/[a-z]/.test(p)) score++
  if (/\d/.test(p)) score++
  if (/[^A-Za-z0-9]/.test(p)) score++
  if (score <= 2) return { score, label: 'Weak', color: 'bg-red-600 dark:bg-red-500' }
  if (score <= 4) return { score, label: 'Fair', color: 'bg-yellow-600 dark:bg-yellow-500' }
  if (score === 5) return { score, label: 'Good', color: 'bg-blue-500' }
  return { score, label: 'Strong', color: 'bg-green-600 dark:bg-green-500' }
}

function ChangePasswordFields({ onClose }: { onClose: () => void }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [refused, setRefused] = useState('')
  const [ok, setOk] = useState(false)
  const strength = passwordStrength(next)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setRefused('')
    if (next !== confirm) { setError('Passwords do not match'); return }
    if (next.length < 12) { setError('New password must be at least 12 characters'); return }
    try {
      const res = await apiFetch('/api/admin-users/me/change-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: current, new_password: next }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }))
        if (res.status === 400) return setRefused(errorDetail(err, res))
        throw new Error(errorDetail(err, res))
      }
      setOk(true)
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  if (ok) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-nominal">Password changed successfully.</p>
        <Button className="w-full" onClick={onClose}>Close</Button>
      </div>
    )
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-3">
      <PasswordInput label="Current password" value={current} onChange={e => setCurrent(e.target.value)} className={inputClass} required
        aria-invalid={!!refused} aria-describedby={refused ? 'current-password-error' : undefined} />
      {refused && <p id="current-password-error" role="alert" className="text-xs text-critical">{refused}</p>}
      <div className="space-y-1">
        <PasswordInput label="New password (12 characters or more)" value={next} onChange={e => setNext(e.target.value)} className={inputClass} required />
        {next.length > 0 && (
          <div className="space-y-1">
            <div className="flex gap-1 h-1">
              {[1,2,3,4,5,6].map(i => (
                <div key={i} className={`flex-1 rounded-full ${i <= strength.score ? strength.color : 'bg-zinc-300 dark:bg-zinc-700'}`} />
              ))}
            </div>
            <p className="text-xs text-muted">{strength.label}. Use capital and small letters, a digit and a symbol.</p>
          </div>
        )}
      </div>
      <PasswordInput label="Confirm new password" value={confirm} onChange={e => setConfirm(e.target.value)} className={inputClass} required />
      {error && <p role="alert" className="text-xs text-critical">{error}</p>}
      <div className="flex gap-2 pt-1">
        <Button className="flex-1" onClick={onClose}>Cancel</Button>
        <Button className="flex-1" variant="primary" type="submit">Change password</Button>
      </div>
    </form>
  )
}

function UserSettingsDialog({ onClose }: { onClose: () => void }) {
  const { username: currentUsername, setToken, role } = useAuth()
  const [newUsername, setNewUsername] = useState(currentUsername ?? '')
  const [usernamePassword, setUsernamePassword] = useState('')
  const [usernameError, setUsernameError] = useState('')
  const [usernameOk, setUsernameOk] = useState(false)
  const [usernameRefused, setUsernameRefused] = useState(false)

  async function handleUsernameSubmit(e: React.FormEvent) {
    e.preventDefault()
    setUsernameError('')
    setUsernameRefused(false)
    try {
      const res = await apiFetch('/api/admin-users/me/change-username', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: usernamePassword, new_username: newUsername }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }))
        setUsernameRefused(res.status === 400)
        throw new Error(errorDetail(err, res))
      }
      const data: { access_token: string } = await res.json()
      const payload = JSON.parse(atob(data.access_token.split('.')[1]))
      setToken(data.access_token, role ?? '', newUsername, payload.auth_provider)
      setUsernameOk(true)
      notify.success('Username updated')
    } catch (err) {
      setUsernameError(errorMessage(err))
    }
  }

  return (
    <Dialog title="User settings" onClose={onClose}>
      <h3 className="mb-2 text-sm font-semibold">Change username</h3>
      {usernameOk ? (
        <p className="text-sm text-nominal">Username changed successfully.</p>
      ) : (
        <form onSubmit={handleUsernameSubmit} className="space-y-3">
          <Field label="New username">
            <input type="text" value={newUsername} onChange={e => setNewUsername(e.target.value)} className={inputClass} required />
          </Field>
          <PasswordInput label="Password, to confirm the new name" value={usernamePassword} onChange={e => setUsernamePassword(e.target.value)} className={inputClass} required
            aria-invalid={usernameRefused} aria-describedby={usernameError ? 'username-error' : undefined} />
          {usernameError && <p id="username-error" role="alert" className="text-xs text-critical">{usernameError}</p>}
          <Button className="w-full" variant="primary" type="submit">Change username</Button>
        </form>
      )}
      <div className="mt-5 border-t border-zinc-200 pt-5 dark:border-white/10">
        <h3 className="mb-2 text-sm font-semibold">Change password</h3>
        <ChangePasswordFields onClose={onClose} />
      </div>
    </Dialog>
  )
}

export function Layout({ children }: { children: React.ReactNode }) {
  const { role, username, authProvider, clear } = useAuth()
  const orgName = useBranding((s) => s.orgName)
  const logoUrl = useBranding((s) => s.logoUrl)
  const theme = useTheme((s) => s.theme)
  const toggleTheme = useTheme((s) => s.toggleTheme)
  const navigate = useNavigate()
  const routerState = useRouterState()
  const current = routerState.location.pathname
  const setPathname = useRoute((s) => s.setPathname)
  const [showUserSettings, setShowUserSettings] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  // Desktop sidebar: full width, or an icon rail that opens while the pointer is over it.
  const [collapsedPref, setCollapsed] = useState(() => {
    try { return localStorage.getItem('efdi-nav-collapsed') === '1' } catch { return false }
  })
  // Below 1024 px the sidebar is always the icon rail, so the page keeps its width; under 768 px it is the overlay menu.
  const [narrow, setNarrow] = useState(() => window.matchMedia('(max-width: 1023px)').matches)
  useEffect(() => {
    const query = window.matchMedia('(max-width: 1023px)')
    const onChange = () => setNarrow(query.matches)
    query.addEventListener('change', onChange)
    return () => query.removeEventListener('change', onChange)
  }, [])
  const collapsed = collapsedPref || narrow
  function toggleCollapsed() {
    setCollapsed((v) => {
      try { localStorage.setItem('efdi-nav-collapsed', v ? '0' : '1') } catch { /* private window */ }
      return !v
    })
  }
  const notifications = useNotifications((s) => s.items)
  const clearNotifications = useNotifications((s) => s.clear)
  const [notifOpen, setNotifOpen] = useState(false)
  const [userMenuOpen, setUserMenuOpen] = useState(false)

  useEffect(() => {
    setPathname(current)
  }, [current, setPathname])


  const announcement = useAnnouncement()
  const showBar = !!announcement.message && !announcement.dismissed
  const topbar = showBar ? '5.5rem' : '3.5rem'
  useEffect(() => { useRoute.setState({ frame: { topbar, collapsed } }) }, [topbar, collapsed])
  const [helpOpen, setHelpOpen] = useState(false)
  const loadLabels = useLabels((s) => s.load)
  useEffect(() => {
    void loadLabels()
  }, [loadLabels])

  async function handleLogout() {
    try {
      await apiFetch('/auth/logout', { method: 'POST' })
    } catch (err) {
      notify.error(`Sign out request failed: ${errorMessage(err)}`)
    } finally {
      clear()
      navigate({ to: '/login' })
    }
  }

  const mode = useMode((s) => s.mode)
  const setMode = useMode((s) => s.setMode)
  const shownMode = modeFor(current, mode)
  useEffect(() => { if (shownMode !== mode) setMode(shownMode) }, [shownMode, mode, setMode])
  const navGroups = sidebar(shownMode, role, authProvider)

  // Under 768 px the sidebar is a drawer: closed, it is off screen and must not take focus.
  const [phone, setPhone] = useState(() => window.matchMedia('(max-width: 767px)').matches)
  useEffect(() => {
    const query = window.matchMedia('(max-width: 767px)')
    const onChange = () => setPhone(query.matches)
    query.addEventListener('change', onChange)
    return () => query.removeEventListener('change', onChange)
  }, [])
  const drawerRef = useRef<HTMLElement>(null)
  useEffect(() => { drawerRef.current!.inert = phone && !sidebarOpen }, [phone, sidebarOpen])
  const menuButton = useRef<HTMLButtonElement>(null)
  const notifButton = useRef<HTMLButtonElement>(null)
  const helpButton = useRef<HTMLButtonElement>(null)
  const userButton = useRef<HTMLButtonElement>(null)
  useDismiss(sidebarOpen, useCallback(() => setSidebarOpen(false), []), menuButton)
  useDismiss(notifOpen, useCallback(() => setNotifOpen(false), []), notifButton)
  useDismiss(helpOpen, useCallback(() => setHelpOpen(false), []), helpButton)
  useDismiss(userMenuOpen, useCallback(() => setUserMenuOpen(false), []), userButton)
  // The menu item that opens the dialog disappears with its menu: focus goes to the menu button first, so the dialog gives it back there.
  function openUserSettings() {
    userButton.current?.focus()
    setUserMenuOpen(false)
    setShowUserSettings(true)
  }

  return (
    <div style={{ '--topbar': topbar } as React.CSSProperties} className="flex h-screen bg-zinc-50 dark:bg-hud-0 text-zinc-900 dark:text-zinc-100">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-2 focus:rounded-md focus:bg-accent-fill focus:text-accent-text focus:text-sm"
      >
        Skip to content
      </a>
      {showBar && (
        <div role="status" className="fixed top-0 left-0 right-0 z-[60] flex h-9 items-center justify-center gap-3 bg-accent-fill px-10 text-sm text-accent-text">
          <span className="rounded bg-black/25 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide">Info</span>
          <span className="truncate">{announcement.message}</span>
          <button onClick={announcement.dismiss} aria-label="Dismiss" className="absolute right-3 flex h-6 w-6 items-center justify-center rounded hover:bg-black/20"><X size={14} /></button>
        </div>
      )}
      <header style={{ top: showBar ? '2.25rem' : 0 }} className="fixed left-0 right-0 z-50 h-14 px-3 md:px-4 flex items-center gap-3 min-w-0 border-b border-zinc-200 dark:border-white/10 bg-white dark:bg-hud-0">
        <button
          ref={menuButton}
          onClick={() => setSidebarOpen(v => !v)}
          className="md:hidden flex items-center justify-center p-2 rounded-md border border-zinc-200 dark:border-white/10 text-zinc-700 dark:text-zinc-300 hover:text-zinc-900 dark:hover:text-white transition-colors"
          aria-label="Toggle menu"
          aria-expanded={sidebarOpen}
        >
          {sidebarOpen ? <X size={16} /> : <Menu size={16} />}
        </button>
        {logoUrl && <img src={logoUrl} alt="" className="w-7 h-7 rounded-md object-contain shrink-0" />}
        <span className="font-display font-bold text-xl tracking-tight truncate">{orgName}</span>
        <button
          onClick={toggleCollapsed}
          aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'}
          className="hidden lg:flex h-9 w-9 items-center justify-center rounded-md text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-100 dark:hover:bg-white/[0.05] transition-colors focus:outline-none focus:ring-2 focus:ring-accent-ring"
        >
          {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
        </button>
        <div className="ml-auto flex items-center gap-1">
          <button
            ref={notifButton}
            onClick={() => { setUserMenuOpen(false); setHelpOpen(false); setNotifOpen((v) => !v) }}
            aria-expanded={notifOpen}
            aria-label="Notifications"
            className="relative flex h-9 w-9 items-center justify-center rounded-md text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-100 dark:hover:bg-white/[0.05] transition-colors focus:outline-none focus:ring-2 focus:ring-accent-ring"
          >
            <Bell size={17} />
            {notifications.length > 0 && <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-red-500" />}
          </button>
          <button
            ref={helpButton}
            onClick={() => { setNotifOpen(false); setUserMenuOpen(false); setHelpOpen((v) => !v) }}
            aria-label="Help and support"
            aria-expanded={helpOpen}
            className="flex h-9 w-9 items-center justify-center rounded-md text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-100 dark:hover:bg-white/[0.05] transition-colors focus:outline-none focus:ring-2 focus:ring-accent-ring"
          >
            <CircleHelp size={17} />
          </button>
          <button
            ref={userButton}
            onClick={() => { setNotifOpen(false); setHelpOpen(false); setUserMenuOpen((v) => !v) }}
            aria-label="User menu"
            aria-expanded={userMenuOpen}
            title={`${username ?? 'User'} (${role ?? ''})`}
            className="ml-1 w-8 h-8 rounded-full bg-accent-fill text-accent-text flex items-center justify-center text-[11px] font-semibold focus:outline-none focus:ring-2 focus:ring-accent-ring"
          >
            {(username ?? '?').slice(0, 2).toUpperCase()}
          </button>
        </div>
      </header>
      {sidebarOpen && (
        <div className="md:hidden fixed inset-0 top-[var(--topbar)] bg-black/50 z-30" onClick={() => setSidebarOpen(false)} />
      )}
      <aside ref={drawerRef} className={cn(
        'group/nav fixed top-[var(--topbar)] bottom-0 left-0 z-40 flex flex-col overflow-hidden border-r border-zinc-200 dark:border-white/10 bg-white dark:bg-hud-0 transition-transform duration-150 ease-out',
        'w-60 max-w-[85vw]',
        sidebarOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0',
        collapsed && 'md:w-16 md:hover:w-60 md:hover:shadow-xl md:focus-within:w-60 md:focus-within:shadow-xl'
      )}>
        <nav className="flex-1 w-60 overflow-y-auto overflow-x-hidden px-2 py-3 space-y-0.5">
          <div role="tablist" aria-label="Console" className={cn('mx-1 mb-1 flex rounded-lg border border-zinc-200 bg-zinc-100 p-0.5 text-sm dark:border-white/10 dark:bg-white/[0.04]', collapsed && 'md:hidden md:group-hover/nav:flex md:group-focus-within/nav:flex')}>
            {([['efdi', 'EFDI', '/'], ['cluster', 'Cluster', '/cluster']] as const).map(([id, label, to]) => (
              <button
                key={id}
                role="tab"
                aria-selected={shownMode === id}
                onClick={() => { setMode(id); setSidebarOpen(false); navigate({ to }) }}
                className={cn('flex-1 rounded-md px-3 py-1 transition-colors', shownMode === id ? 'bg-white text-zinc-900 shadow-sm dark:bg-white/10 dark:text-white' : 'text-muted hover:text-zinc-900 dark:hover:text-white')}
              >
                {label}
              </button>
            ))}
          </div>
          {navGroups.map(({ label, entries }) => (
            <div key={label} className="space-y-0.5">
              <div className={cn(
                'px-3 pt-3 pb-1 text-[11px] font-medium uppercase tracking-wide text-muted whitespace-nowrap',
                collapsed && 'md:opacity-0 md:group-hover/nav:opacity-100 md:group-focus-within/nav:opacity-100 transition-opacity'
              )}>{label}</div>
              {entries.map(({ to, label: itemLabel }) => { const Icon = ICONS[to]; return (
                <Link
                  key={to}
                  to={to}
                  title={collapsed ? itemLabel : undefined}
                  onClick={() => setSidebarOpen(false)}
                  className={cn(
                    'flex items-center gap-3 px-3 py-2 rounded-md text-sm whitespace-nowrap transition-colors',
                    current === to
                      ? 'bg-accent-fill/15 text-zinc-900 dark:text-white'
                      : 'text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-100 dark:hover:bg-white/[0.05]'
                  )}
                >
                  <Icon size={16} className={cn('shrink-0', current === to && 'text-link')} />
                  <span className={cn(collapsed && 'md:opacity-0 md:group-hover/nav:opacity-100 md:group-focus-within/nav:opacity-100 transition-opacity')}>{itemLabel}</span>
                </Link>
              ) })}
            </div>
          ))}
        </nav>
        <div className="w-60 p-2 border-t border-zinc-200 dark:border-white/10 space-y-0.5">
          <a
            href={DOCS_URL}
            target="_blank"
            rel="noopener noreferrer"
            title={collapsed ? 'Documentation' : undefined}
            className="flex items-center gap-3 px-3 py-2 rounded-md text-sm whitespace-nowrap text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-100 dark:hover:bg-white/[0.05] transition-colors"
          >
            <BookOpen size={16} className="shrink-0" />
            <span className={cn(collapsed && 'md:opacity-0 md:group-hover/nav:opacity-100 md:group-focus-within/nav:opacity-100 transition-opacity')}>Documentation</span>
          </a>
          <div className={cn('mx-1 mt-1 rounded-md border border-zinc-200 px-3 py-2 text-xs text-muted whitespace-nowrap dark:border-white/10', collapsed && 'md:opacity-0 md:group-hover/nav:opacity-100 md:group-focus-within/nav:opacity-100 transition-opacity')}>
            <div className="flex items-center justify-between gap-3"><span>WebUI</span><span className="font-medium text-zinc-700 dark:text-zinc-300">{__APP_VERSION__}</span></div>
          </div>
        </div>
      </aside>
      {helpOpen && (
        <div className="fixed top-[var(--topbar)] right-3 mt-1 w-56 rounded-md border border-zinc-200 dark:border-white/10 hud-glass shadow-lg z-50 overflow-hidden" onClick={() => setHelpOpen(false)}>
          <p className="px-3 py-2.5 text-sm text-zinc-800 dark:text-zinc-200 border-b border-zinc-200 dark:border-white/10">Help and Support</p>
          <div className="p-1">
            {[['Documentation', DOCS_URL], ['Troubleshooting', TROUBLESHOOTING_URL]].map(([label, href]) => (
              <a key={label} href={href} target="_blank" rel="noopener noreferrer" className="flex items-center justify-between gap-3 w-full px-3 py-2 rounded-md text-sm text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                {label}<ExternalLink size={13} />
              </a>
            ))}
          </div>
        </div>
      )}
      {notifOpen && (
            <div className="fixed top-[var(--topbar)] right-3 mt-1 w-72 max-w-[calc(100vw-1.5rem)] rounded-md border border-zinc-200 dark:border-white/10 hud-glass shadow-lg z-50 max-h-80 overflow-y-auto">
              <div className="flex items-center justify-between px-3 py-2 border-b border-zinc-200 dark:border-white/10">
                <span className="hud-label text-xs font-semibold text-muted">Notifications</span>
                <button onClick={clearNotifications} className="text-xs text-link hover:underline">Clear all</button>
              </div>
              {notifications.length === 0 ? (
                <p className="px-3 py-4 text-center text-sm text-muted">No notifications yet</p>
              ) : (
                notifications.map((n) => {
                  const content = <><span className={`w-1.5 h-1.5 shrink-0 rounded-full mt-1.5 ${n.type === 'success' ? 'bg-green-500' : 'bg-red-500'}`} /><div className="flex-1 min-w-0"><p className="text-sm text-zinc-900 dark:text-zinc-200 break-words">{n.message}</p><p className="text-xs text-muted">{new Date(n.timestamp).toLocaleTimeString()}</p></div></>
                  return role === 'superadmin' ? <button key={n.id} data-testid="notification" onClick={() => { setNotifOpen(false); navigate({ to: '/logs' }) }} title="View logs" className="flex items-start gap-2 w-full text-left px-3 py-2 border-b border-zinc-100 dark:border-white/5 last:border-0 hover:bg-zinc-100 dark:hover:bg-white/[0.05] transition-colors">{content}</button> : <div key={n.id} data-testid="notification" className="flex items-start gap-2 px-3 py-2 border-b border-zinc-100 dark:border-white/5 last:border-0">{content}</div>
                })
              )}
            </div>
      )}
      {userMenuOpen && (
            <div className="fixed top-[var(--topbar)] right-3 mt-1 w-60 max-w-[calc(100vw-1.5rem)] rounded-md border border-zinc-200 dark:border-white/10 hud-glass shadow-lg z-50 overflow-hidden">
              <div className="px-3 py-2.5 border-b border-zinc-200 dark:border-white/10">
                <p className="text-sm text-zinc-800 dark:text-zinc-200 truncate">{username}</p>
                <p className="text-xs text-muted">{role}</p>
              </div>
              <div className="p-1">
                {authProvider === 'local' && <>
                  <button onClick={openUserSettings} className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                    <User size={16} />
                    Profile settings
                  </button>
                  <button onClick={openUserSettings} className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                    <KeyRound size={16} />
                    Change password
                  </button>
                </>}
                {canOpen('/ui-settings', role) && <button onClick={() => { setUserMenuOpen(false); navigate({ to: '/ui-settings' }) }} className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                  <Settings2 size={16} />
                  WebUI settings
                </button>}
                <button onClick={() => { toggleTheme(); setUserMenuOpen(false) }} className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                  {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
                  {theme === 'dark' ? 'Light mode' : 'Dark mode'}
                </button>
              </div>
              <div className="p-1 border-t border-zinc-200 dark:border-white/10">
                <button onClick={() => { setUserMenuOpen(false); handleLogout() }} className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-muted hover:text-zinc-900 dark:hover:text-white hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                  <LogOut size={16} />
                  Log out
                </button>
              </div>
            </div>
      )}
      <main id="main-content" tabIndex={-1} className={cn('flex-1 min-w-0 overflow-auto pt-[var(--topbar)] isolate', collapsed ? 'md:pl-16' : 'md:pl-60')}>{children}</main>
      {showUserSettings && <UserSettingsDialog onClose={() => setShowUserSettings(false)} />}
    </div>
  )
}
