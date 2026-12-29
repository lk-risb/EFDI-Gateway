import {LoadView} from '@/components/ui/load-view'
import {useLoad} from '@/hooks/useLoad'
import {Dialog} from '@/components/ui/dialog'
import {Toggle} from '@/components/ui/toggle'
import {useEffect, useRef, useState} from 'react'
import {Settings2} from 'lucide-react'
import {apiFetch, apiJson, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useAuth} from '@/store/auth'
import {cn} from '@/lib/utils'

interface StreamInfo {
  name: string
  ready: boolean
  tracks: string[]
  readers: number
  bytes_received: number | null
}

interface KlvData {
  time: string | null
  checksum_ok: boolean
  values: Record<string, number | string>
  units: Record<string, string>
}

interface RecordingSegment {
  file: string
  modified: number
}

interface MediamtxSettings {
  log_level: string
  rtmp_enabled: boolean
  rtsp_enabled: boolean
  rtsp_tcp_only: boolean
  webrtc_enabled: boolean
  webrtc_encryption: boolean
  srt_enabled: boolean
  srt_publish_passphrase?: string
  srt_publish_passphrase_set: boolean
  record_segment_minutes: number
  record_retention_minutes: number
}

// Proxied through THIS already-HTTPS-trusted origin (Caddyfile's
// /mediamtx-whep/* handle_path -> 127.0.0.1:8889) rather than dialed
// directly against MediaMTX's own port. MediaMTX's WebRTC listener is
// plain HTTP by default (mediamtx.yml's webrtcEncryption) — a direct fetch
// from this HTTPS page against a plain-HTTP port gets blocked outright by
// the browser's own mixed-content policy (a bare "NetworkError when
// attempting to fetch resource", no further detail), independent of
// whether that port could actually serve the request. Proxying is a
// server-to-server hop from Caddy's point of view, so mixed-content rules
// don't apply, and it works regardless of MediaMTX's own encryption
// setting — no second self-signed cert for operators to trust, and no
// breakage every time that setting's checked-in default gets pulled from
// git. WebRTC's actual media (ICE/UDP on webrtcLocalUDPAddress :8189)
// still flows directly between the browser and MediaMTX either way — only
// the HTTP signaling request is proxied.
function whepPathFor(name: string): string {
  return `/mediamtx-whep/${encodeURIComponent(name)}/whep`
}

// One WHEP session per stream name, shared by whichever <video> element(s)
// currently want to show it (the grid tile, the enlarged view, or both at
// once while the enlarge transition is in flight). Previously each of
// StreamTile/EnlargedStream owned its own RTCPeerConnection and the tile
// closed its connection the instant you opened the enlarged view — that
// fixed mediamtx double-counting readers, but traded it for a visible
// restart (new WHEP negotiation, new ICE handshake, wait for the next
// keyframe) every time you maximized a tile. A MediaStream can be assigned
// as srcObject on more than one <video> element simultaneously with no
// extra network/WHEP cost — mediamtx still only sees one reader — so
// sharing the connection here fixes both problems: no doubled reader count,
// and maximizing just re-points an existing live MediaStream at a bigger
// <video> instead of reconnecting.
interface SharedConnection {
  pc: RTCPeerConnection
  stream: MediaStream | null
  listeners: Set<(stream: MediaStream) => void>
}
const sharedConnections = new Map<string, SharedConnection>()

function subscribeStream(name: string, onStream: (stream: MediaStream) => void): () => void {
  let entry = sharedConnections.get(name)
  if (!entry) {
    const pc = new RTCPeerConnection()
    entry = {pc, stream: null, listeners: new Set()}
    sharedConnections.set(name, entry)
    pc.addTransceiver('video', {direction: 'recvonly'})
    pc.addTransceiver('audio', {direction: 'recvonly'})
    pc.ontrack = (event) => {
      const current = sharedConnections.get(name)
      if (!current) return
      current.stream = event.streams[0]
      current.listeners.forEach(fn => fn(event.streams[0]))
    }
    ;(async () => {
      try {
        const offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        // apiFetch adds the session's bearer token (the proxy checks it before it forwards to mediamtx) and refreshes it once on a 401
        const response = await apiFetch(whepPathFor(name), {
          method: 'POST',
          headers: {'Content-Type': 'application/sdp'},
          body: offer.sdp,
        })
        if (!response.ok) throw new Error(`WHEP negotiation failed (HTTP ${response.status})`)
        const answer = await response.text()
        await pc.setRemoteDescription({type: 'answer', sdp: answer})
      } catch {
        closeStream(name)  // negotiation failed — drop it so the next subscriber retries fresh
      }
    })()
  }
  entry.listeners.add(onStream)
  if (entry.stream) onStream(entry.stream)
  return () => {
    const current = sharedConnections.get(name)
    if (!current) return
    current.listeners.delete(onStream)
    // Nothing left watching this stream (tile polled it away, enlarged view
    // closed) — tear down the real connection instead of leaking it.
    if (current.listeners.size === 0) closeStream(name)
  }
}

function closeStream(name: string) {
  const entry = sharedConnections.get(name)
  if (!entry) return
  entry.pc.close()
  sharedConnections.delete(name)
}

// MISB ST 0601 values a source sends next to its video (position, look direction, time): a short block of the items present
function klvLines(klv: KlvData): string[] {
  const v = klv.values
  const n = (key: string, digits = 1) => (typeof v[key] === 'number' ? (v[key] as number).toFixed(digits) : null)
  const lines: string[] = []
  if (v.platform) lines.push(String(v.platform))
  const lat = n('sensor_lat', 5), lon = n('sensor_lon', 5)
  if (lat && lon) lines.push(`${lat}, ${lon}`)
  const alt = n('sensor_alt_msl', 0)
  if (alt) lines.push(`alt ${alt} m`)
  const hpr = [['hdg', 'platform_heading'], ['pitch', 'platform_pitch'], ['roll', 'platform_roll']]
    .map(([label, key]) => (n(key) ? `${label} ${n(key)}°` : null)).filter(Boolean)
  if (hpr.length) lines.push(hpr.join(' '))
  const az = n('sensor_rel_azimuth'), el = n('sensor_rel_elevation')
  if (az || el) lines.push(`sensor az ${az ?? '-'}° el ${el ?? '-'}°`)
  const fc = n('frame_center_lat', 5), fl = n('frame_center_lon', 5)
  if (fc && fl) lines.push(`centre ${fc}, ${fl}`)
  const range = n('slant_range', 0)
  if (range) lines.push(`range ${range} m`)
  if (klv.time) lines.push(klv.time.slice(11, 19) + ' UTC')
  if (!klv.checksum_ok) lines.push('checksum mismatch')
  return lines
}

function KlvOverlay({klv, large}: {klv?: KlvData; large?: boolean}) {
  if (!klv) return null
  const lines = klvLines(klv)
  if (lines.length === 0) return null
  return (
    <div
      className={cn(
        'pointer-events-none absolute left-2 top-2 z-10 rounded bg-black/65 px-2 py-1 font-mono leading-snug text-nominal',
        large ? 'text-sm' : 'text-[10px]'
      )}
      aria-label="KLV metadata"
    >
      <div className="text-[9px] uppercase tracking-wide text-nominal">KLV</div>
      {lines.map((line, i) => <div key={i}>{line}</div>)}
    </div>
  )
}

function StreamTile({stream, klv, onClick}: {
  stream: StreamInfo; klv?: KlvData; onClick: () => void
}) {
  const videoRef = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    const video = videoRef.current
    if (!stream.ready || !video) return
    return subscribeStream(stream.name, s => {
      if (video.srcObject !== s) video.srcObject = s
    })
  }, [stream.name, stream.ready])

  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`Enlarge ${stream.name}, ${stream.ready ? `${stream.readers} viewing` : 'no signal'}`}
      className="hud-card hud-glass relative block aspect-video w-full cursor-pointer overflow-hidden border border-zinc-200 bg-black text-left dark:border-white/10"
    >
      <KlvOverlay klv={klv} />
      {stream.ready ? (
        <video ref={videoRef} autoPlay muted playsInline className="h-full w-full object-contain" />
      ) : (
        <div className="flex h-full items-center justify-center text-xs text-muted">no signal</div>
      )}
      <div className="absolute inset-x-0 bottom-0 flex items-center justify-between bg-black/60 px-2 py-1 font-mono text-[11px] text-white">
        <span className="truncate">{stream.name}</span>
        <span>{stream.readers} viewing</span>
      </div>
    </button>
  )
}

function EnlargedStream({name, klv, retentionMinutes, onClose}: {
  name: string; klv?: KlvData; retentionMinutes: number; onClose: () => void
}) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const [segments, setSegments] = useState<RecordingSegment[]>([])
  const [scrubSeconds, setScrubSeconds] = useState(0)
  const [live, setLive] = useState(true)
  const windowSeconds = retentionMinutes * 60

  useEffect(() => {
    async function loadSegments() {
      try {
        setSegments(await apiJson<RecordingSegment[]>(`/api/streams/${encodeURI(name)}/recordings`))
      } catch {
        // Recording is best-effort context for the scrub bar, not required for live viewing.
      }
    }
    loadSegments()
    const interval = setInterval(loadSegments, 15000)
    return () => clearInterval(interval)
  }, [name])

  useEffect(() => {
    const video = videoRef.current
    // Joins the SAME shared connection the grid tile is already using (or
    // starts one, if this path somehow isn't tiled anywhere) — no fresh
    // negotiation, no reconnect flash, no wait for the next keyframe.
    if (!video || !live) return
    return subscribeStream(name, s => {
      if (video.srcObject !== s) video.srcObject = s
    })
  }, [name, live])

  function handleScrub(seconds: number) {
    setScrubSeconds(seconds)
    if (seconds === 0) {
      // Back to the live feed: drop the recording the scrub loaded so the live MediaStream is what plays again.
      videoRef.current?.removeAttribute('src')
      setLive(true)
      return
    }
    setLive(false)
    const video = videoRef.current
    if (!video || segments.length === 0) return
    // Each segment file's mtime is roughly its END time (mediamtx names/
    // closes it once the configured recordSegmentDuration elapses) — the
    // first segment ending at or after the target instant is the one
    // covering it.
    const targetTime = Date.now() / 1000 - seconds
    const target = segments.find(s => s.modified >= targetTime) ?? segments[segments.length - 1]
    const offsetIntoSegment = Math.max(0, target.modified - targetTime)
    video.srcObject = null
    video.src = `/api/streams/${encodeURI(name)}/recordings/${target.file}#t=${offsetIntoSegment.toFixed(1)}`
  }

  return (
    <Dialog title={name} onClose={onClose} className="h-[90dvh] w-[min(72rem,calc(100vw-1rem))] open:flex open:flex-col">
      <KlvOverlay klv={klv} large />
      <video
        ref={videoRef}
        autoPlay
        muted={live}
        controls={!live}
        playsInline
        className="min-h-0 flex-1 object-contain"
      />
      <div className="mt-4 flex items-center gap-3">
        {/* The bar is a timeline: the right end is the live feed, dragging left goes back in time up to the
            retention window, and dragging back to the right end (or pressing LIVE) returns to live. */}
        <span className="w-14 font-mono text-xs text-muted">-{retentionMinutes}m</span>
        <input
          type="range"
          min={0}
          max={windowSeconds}
          step={5}
          aria-label="Time in the recording"
          value={windowSeconds - scrubSeconds}
          onChange={e => handleScrub(windowSeconds - Number(e.target.value))}
          className="h-6 flex-1"
          disabled={segments.length === 0 && scrubSeconds === 0}
        />
        <button
          type="button"
          onClick={() => handleScrub(0)}
          disabled={live}
          className={cn(
            'min-h-6 w-14 text-right font-mono text-xs',
            live ? 'cursor-default font-semibold' : 'text-muted hover:underline'
          )}
        >
          LIVE
        </button>
      </div>
    </Dialog>
  )
}

const inputClass = 'w-24 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1 text-sm text-zinc-900 focus:outline-none focus:ring-2 focus:ring-accent-ring disabled:opacity-50 dark:border-white/10 dark:bg-zinc-950 dark:text-white'

function MediamtxSettingsPanel({settings, canWrite, onSaved}: {
  settings: MediamtxSettings; canWrite: boolean; onSaved: (s: MediamtxSettings) => void
}) {
  const [draft, setDraft] = useState(settings)
  const [saving, setSaving] = useState(false)

  useEffect(() => setDraft(settings), [settings])

  const dirty = JSON.stringify(draft) !== JSON.stringify(settings)

  async function save() {
    setSaving(true)
    try {
      const result = await apiJson<MediamtxSettings & {restarted: boolean}>('/api/streams/config', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(draft),
      })
      onSaved(result)
      notify.success(result.restarted
        ? 'mediamtx settings saved and restarted'
        : 'mediamtx settings saved — restart it from Runtime Control to apply')
    } catch (e) {
      notify.error(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="hud-glass relative mb-6 rounded-md border border-zinc-200 p-5 dark:border-white/10">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 pb-4 dark:border-white/10">
        <div className="flex items-start gap-3">
          <div className="mt-0.5 rounded-md border border-accent-ring/30 bg-accent-ring/10 p-2 text-link">
            <Settings2 size={16} />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">mediamtx settings</h2>
            <p className="mt-1 text-xs text-muted">
              {canWrite
                ? 'Saving writes compose/bridges/vendors/mediamtx/mediamtx.yml and restarts mediamtx to apply it.'
                : 'Your role can view mediamtx settings but only a superadmin can change them.'}
            </p>
          </div>
        </div>
        {canWrite && (
          <button
            onClick={save}
            disabled={!dirty || saving}
            className="min-h-6 rounded-md bg-accent-fill px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
          >
            {saving ? 'Saving…' : 'Save & restart'}
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 gap-x-8 gap-y-4 md:grid-cols-2">
        <Toggle className="max-w-sm"
          label="RTMP ingest"
          help="Drone/FreeFlight push, port 1935"
          checked={draft.rtmp_enabled}
          disabled={!canWrite}
          onChange={v => setDraft({...draft, rtmp_enabled: v})}
        />
        <Toggle className="max-w-sm"
          label="RTSP egress"
          help="TAK / SitaWare pull, port 8554"
          checked={draft.rtsp_enabled}
          disabled={!canWrite}
          onChange={v => setDraft({...draft, rtsp_enabled: v})}
        />
        <Toggle className="max-w-sm"
          label="RTSP: TCP only"
          help="Keep on — RTSP-over-UDP fails through most NAT/relay paths (see Troubleshooting)"
          checked={draft.rtsp_tcp_only}
          disabled={!canWrite}
          onChange={v => setDraft({...draft, rtsp_tcp_only: v})}
        />
        <Toggle className="max-w-sm"
          label="WebRTC (live tiles)"
          help="This page's own grid + enlarged view, port 8889"
          checked={draft.webrtc_enabled}
          disabled={!canWrite}
          onChange={v => setDraft({...draft, webrtc_enabled: v})}
        />
        <Toggle className="max-w-sm"
          label="WebRTC encryption"
          help="HTTPS handshake — leave off unless this host is reachable outside the NetBird overlay"
          checked={draft.webrtc_encryption}
          disabled={!canWrite}
          onChange={v => setDraft({...draft, webrtc_encryption: v})}
        />
        <Toggle className="max-w-sm"
          label="SRT ingest"
          help="Alternate to RTMP with built-in packet-loss recovery, port 8890 — enable if a drone/GCS offers it"
          checked={draft.srt_enabled}
          disabled={!canWrite}
          onChange={v => setDraft({...draft, srt_enabled: v})}
        />
      </div>

      <div className="mt-6 border-t border-zinc-200 pt-4 dark:border-white/10">
        <label className="block max-w-md">
          <span className="text-sm text-zinc-700 dark:text-zinc-300">SRT publish passphrase</span>
          <input
            type="password"
            autoComplete="new-password"
            minLength={10} maxLength={79}
            value={draft.srt_publish_passphrase ?? ''}
            disabled={!canWrite}
            placeholder={settings.srt_publish_passphrase_set ? 'set — type to replace' : 'not set (anyone can publish over SRT)'}
            onChange={e => setDraft({...draft, srt_publish_passphrase: e.target.value})}
            className={cn(inputClass, 'mt-1 block w-full')}
          />
          <p className="mt-1 text-xs text-muted">
            10-79 characters. Publishers must send this exact passphrase and a streamid of{' '}
            <code className="break-all">publish:&lt;path&gt;</code>. Write-only: never shown again after saving.
            Stored in mediamtx.yml — do not commit that file once it holds a passphrase.
          </p>
        </label>
        {canWrite && settings.srt_publish_passphrase_set && (
          <button
            type="button"
            onClick={() => setDraft({...draft, srt_publish_passphrase: ''})}
            className="mt-2 min-h-6 text-xs text-critical underline"
          >
            Clear passphrase
          </button>
        )}
      </div>

      <div className="mt-6 grid grid-cols-1 gap-x-8 gap-y-4 border-t border-zinc-200 pt-4 dark:border-white/10 md:grid-cols-3">
        <label className="block">
          <span className="text-sm text-zinc-700 dark:text-zinc-300">Log level</span>
          <select
            value={draft.log_level}
            disabled={!canWrite}
            onChange={e => setDraft({...draft, log_level: e.target.value})}
            className={cn(inputClass, 'mt-1 block w-full')}
          >
            {['error', 'warn', 'info', 'debug'].map(level => (
              <option key={level} value={level}>{level}</option>
            ))}
          </select>
        </label>
        <label className="block">
          <span className="text-sm text-zinc-700 dark:text-zinc-300">Recording segment (minutes)</span>
          <input
            type="number" min={1} max={60}
            value={draft.record_segment_minutes}
            disabled={!canWrite}
            onChange={e => setDraft({...draft, record_segment_minutes: Number(e.target.value)})}
            className={cn(inputClass, 'mt-1 block w-full')}
          />
        </label>
        <label className="block">
          <span className="text-sm text-zinc-700 dark:text-zinc-300">Recording retention (minutes)</span>
          <input
            type="number" min={1} max={1440}
            value={draft.record_retention_minutes}
            disabled={!canWrite}
            onChange={e => setDraft({...draft, record_retention_minutes: Number(e.target.value)})}
            className={cn(inputClass, 'mt-1 block w-full')}
          />
          <p className="mt-1 text-xs text-muted">Also sets the enlarged tile's scrub-back range.</p>
        </label>
      </div>
    </section>
  )
}

// Ported from the deleted routes/streams.tsx — the Terminal tab hosts this
// below the live map instead of a separate Streams tab. No data link
// between a map entity and a stream tile: a drone's RTMP path is whatever
// an operator typed into its GCS app, not something EFDI can associate
// with a specific tracked uid (see docs/11-troubleshooting.md's TAK UAS
// Tool video note for the same limitation on the TAK side).
export function StreamsPanel() {
  const {role} = useAuth()
  const [enlarged, setEnlarged] = useState<string | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const wall = useLoad(() => apiJson<StreamInfo[]>('/api/streams'), {every: 5000})
  // Optional: a failure here must never disturb the video wall.
  const metadata = useLoad(async () => (await apiJson<{streams: Record<string, KlvData>}>('/api/streams/klv')).streams, {every: 2000, quiet: true})
  const config = useLoad(() => apiJson<MediamtxSettings>('/api/streams/config'), {quiet: true})
  const streams = wall.load.data ?? []
  const klv = (metadata.load.error ? undefined : metadata.load.data) ?? {}
  const [saved, setSaved] = useState<MediamtxSettings | null>(null)
  const settings = saved ?? config.load.data

  return (
    <div>
      <div className="mb-4 flex items-center justify-between gap-3">
        <div className="flex items-baseline gap-3">
          <h2 className="hud-label text-sm text-zinc-700 dark:text-zinc-300">Video streams</h2>
          {wall.load.data && <span className="hud-label text-xs text-muted">{streams.length} active</span>}
        </div>
        <button
          type="button"
          onClick={() => setShowSettings(v => !v)}
          className="flex min-h-6 items-center gap-1.5 rounded-md border border-zinc-300 px-2.5 py-1 text-xs text-zinc-600 hover:bg-zinc-100 dark:border-white/15 dark:text-zinc-300 dark:hover:bg-zinc-800"
        >
          <Settings2 size={13} /> {showSettings ? 'Hide settings' : 'mediamtx settings'}
        </button>
      </div>
      {showSettings && (settings ? (
        <MediamtxSettingsPanel
          settings={settings}
          canWrite={role === 'superadmin'}
          onSaved={setSaved}
        />
      ) : <div className="mb-4"><LoadView load={config.load} onRetry={() => void config.reload()}>{() => null}</LoadView></div>)}
      <div className="mb-4 empty:hidden"><LoadView load={wall.load} onRetry={() => void wall.reload()}>{() => null}</LoadView></div>
      {!wall.load.data ? null : streams.length === 0 ? (
        <p className="text-sm text-muted">
          No drone feeds connected. Point FreeFlight's RTMP URL at this router's mediamtx service to see it here.
        </p>
      ) : (
        <div className={cn('grid grid-cols-2 gap-4', 'lg:grid-cols-3 xl:grid-cols-4')}>
          {streams.map(s => (
            <StreamTile
              key={s.name}
              stream={s}
              klv={klv[s.name]}
              onClick={() => setEnlarged(s.name)}
            />
          ))}
        </div>
      )}
      {enlarged && (
        <EnlargedStream
          name={enlarged}
          klv={klv[enlarged]}
          retentionMinutes={settings?.record_retention_minutes ?? 10}
          onClose={() => setEnlarged(null)}
        />
      )}
    </div>
  )
}
