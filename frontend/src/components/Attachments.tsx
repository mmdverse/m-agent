import React from 'react'
import { FileText, Image as ImageIcon, Music, Film, FileArchive, Paperclip } from 'lucide-react'

const IMAGE_EXT = /\.(png|jpe?g|jfif|webp|gif|bmp|tiff?|avif|heic|heif|ico|svg|p[pgm]m)$/i
const AUDIO_EXT = /\.(mp3|wav|ogg|oga|opus|m4a|aac|flac|wma|aiff|amr)$/i
const VIDEO_EXT = /\.(mp4|mov|webm|mkv|avi|m4v|3gp|mpeg|mpg|wmv|flv)$/i
const ARCHIVE_EXT = /\.(zip|tar|gz|tgz|bz2|tbz2|xz|txz|7z|rar|zst)$/i

export interface AttachmentInfo {
  path: string
  name?: string
  extension?: string
  mime_type?: string
  size?: number
  category?: string
  url?: string
}

export const attachmentUrl = (path: string) =>
  `/api/files/download?path=${encodeURIComponent(path)}`

export const normalizeAttachments = (metadata?: Record<string, any>): AttachmentInfo[] => {
  if (!metadata) return []
  const files = metadata.files
  if (Array.isArray(files) && files.length) return files
  const paths = metadata.attachments
  if (Array.isArray(paths)) return paths.map((p: any) => typeof p === 'string' ? { path: p } : p).filter((x: any) => x?.path)
  return []
}

const formatSize = (n?: number) => {
  if (!n) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

export const AttachmentStrip: React.FC<{ files: AttachmentInfo[]; dark?: boolean }> = ({ files, dark }) => {
  if (!files?.length) return null
  return <div className="flex flex-wrap gap-1.5 mb-2">
    {files.map((f, i) => {
      const name = f.name || f.path.split('/').pop() || f.path
      const cat = f.category || (IMAGE_EXT.test(name) ? 'image'
        : AUDIO_EXT.test(name) ? 'audio'
        : VIDEO_EXT.test(name) ? 'video'
        : ARCHIVE_EXT.test(name) ? 'archive' : 'document')
      const href = f.url || attachmentUrl(f.path)
      const Icon = cat === 'image' ? ImageIcon : cat === 'audio' ? Music
        : cat === 'video' ? Film : cat === 'archive' ? FileArchive : FileText
      const thumb = cat === 'image'
      return <a key={`${f.path}-${i}`} href={href} target="_blank" rel="noreferrer"
        title={f.path}
        className="inline-flex items-center gap-2 max-w-full rounded-xl px-2 py-1.5 text-[11px] transition hover:opacity-90"
        style={{ background: dark ? 'rgba(255,255,255,0.10)' : 'rgba(0,0,0,0.10)' }}>
        {thumb
          ? <img src={href} alt={name} className="w-9 h-9 rounded-lg object-cover shrink-0"
              onError={e => { (e.currentTarget as HTMLImageElement).style.display = 'none' }}/>
          : <span className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0"
              style={{ background: dark ? 'rgba(255,255,255,0.12)' : 'rgba(0,0,0,0.08)' }}>
              <Icon size={14}/>
            </span>}
        <span className="min-w-0 flex flex-col leading-tight">
          <span className="truncate max-w-[160px] font-medium flex items-center gap-1">
            <Paperclip size={10} className="shrink-0 opacity-70"/>{name}</span>
          {formatSize(f.size) && <span className="opacity-60 text-[9px]">{formatSize(f.size)}</span>}
        </span>
      </a>
    })}
  </div>
}
