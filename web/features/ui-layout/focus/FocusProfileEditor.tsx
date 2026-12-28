'use client'

import { createElement, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { UserRound } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { GitHubAccountField } from '@/components/feedback/GitHubAccountField'
import { AVATAR_ICONS } from '@/components/UserAvatar'
import { AVATAR_COLOR_NAMES, AVATAR_COLORS, AVATAR_ICON_NAMES, parseAvatarMarker } from '@/lib/avatar'
import { Button } from '@/shared/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'
import { cropToSquareBlob, MAX_SOURCE_BYTES } from '@/lib/avatar-image'
import { saveProfile, type LocalProfile } from './useFocusProfile'

export function LocalAvatar({
  name,
  image,
  size = 28,
}: Pick<LocalProfile, 'name' | 'image'> & { size?: number }) {
  const picked = parseAvatarMarker(image)
  return (
    <span
      aria-hidden
      className="dt-profile-avatar"
      style={{
        width: size,
        height: size,
        fontSize: size * 0.49,
        ...(picked.kind === 'icon' && { background: AVATAR_COLORS[picked.color], color: '#fff' }),
      }}
    >
      {picked.kind === 'icon' ? (
        createElement(AVATAR_ICONS[picked.icon], { size: Math.round(size * 0.55), strokeWidth: 1.8 })
      ) : image ? (
        // Local, already downscaled data URL.
        // eslint-disable-next-line @next/next/no-img-element
        <img src={image} alt="" width={size} height={size} />
      ) : (
        Array.from(name.trim())[0]?.toUpperCase() || <UserRound size={size * 0.56} />
      )}
    </span>
  )
}

export function FocusProfileEditor({
  profile,
  close,
}: {
  profile: LocalProfile
  close: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(profile.name)
  const [bio, setBio] = useState(profile.bio)
  const [image, setImage] = useState(profile.image)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const formId = useId()
  const picked = parseAvatarMarker(image)
  const icon = picked.kind === 'icon' ? picked.icon : ''
  const [color, setColor] = useState(picked.kind === 'icon' ? picked.color : 'blue')

  async function readImage(file: File) {
    if (file.size > MAX_SOURCE_BYTES) return setError(t('Image is too large'))
    setBusy(true)
    setError('')
    try {
      const blob = await cropToSquareBlob(file)
      const url = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result))
        reader.onerror = reject
        reader.readAsDataURL(blob)
      })
      setImage(url)
    } catch {
      setError(t('Could not read that image.'))
    } finally {
      setBusy(false)
    }
  }

  return createPortal(
    <Dialog
      open
      size="sm"
      title={t('My profile')}
      description={t('profileMenu.localHint')}
      busy={busy}
      onClose={close}
      closeLabel={t('Close')}
      footer={
        <>
          <Button variant="ghost" onClick={close} disabled={busy}>
            {t('Cancel')}
          </Button>
          <Button type="submit" form={formId} disabled={busy}>
            {t('Save changes')}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        className="dt-profile-form"
        onSubmit={event => {
          event.preventDefault()
          if (busy) return
          setBusy(true)
          setError('')
          void saveProfile({ name: name.trim(), bio: bio.trim(), image }).then(saved => {
            setBusy(false)
            if (saved) close()
            else setError(t('Save failed. Your edits are kept. Try again.'))
          })
        }}
      >
        <div className="flex flex-wrap items-center gap-3">
          <LocalAvatar name={name} image={image} size={54} />
          <input
            ref={input}
            type="file"
            hidden
            accept="image/png,image/jpeg,image/webp"
            onChange={event => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (file) void readImage(file)
            }}
          />
          <Button
            variant="secondary"
            size="sm"
            loading={busy}
            onClick={() => input.current?.click()}
          >
            {t('Upload image')}
          </Button>
          {image && (
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => setImage('')}>
              {t('Remove image')}
            </Button>
          )}
        </div>
        <div className="dt-avatar-picker">
          <div role="group" aria-label={t('Or pick an icon')} className="dt-avatar-icons">
            {AVATAR_ICON_NAMES.map(option => (
              <button
                key={option}
                type="button"
                aria-label={option}
                aria-pressed={option === icon}
                disabled={busy}
                style={option === icon ? { background: AVATAR_COLORS[color], color: '#fff' } : undefined}
                onClick={() => setImage(`icon:${option}:${color}`)}
              >
                {createElement(AVATAR_ICONS[option], { size: 18, strokeWidth: 1.7 })}
              </button>
            ))}
          </div>
          {icon && (
            <div role="group" aria-label={t('Color')} className="dt-avatar-colors">
              {AVATAR_COLOR_NAMES.map(option => (
                <button
                  key={option}
                  type="button"
                  aria-label={option}
                  aria-pressed={option === color}
                  disabled={busy}
                  style={{ background: AVATAR_COLORS[option], color: AVATAR_COLORS[option] }}
                  onClick={() => {
                    setColor(option)
                    setImage(`icon:${icon}:${option}`)
                  }}
                />
              ))}
            </div>
          )}
        </div>
        <label>
          {t('profileMenu.name')}
          <input
            data-autofocus
            autoComplete="nickname"
            maxLength={32}
            placeholder={t('profileMenu.local')}
            value={name}
            onChange={event => setName(event.target.value)}
          />
        </label>
        <label>
          {t('profileMenu.bio')}
          <textarea
            rows={3}
            maxLength={160}
            value={bio}
            onChange={event => setBio(event.target.value)}
          />
        </label>
        <GitHubAccountField />
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </form>
    </Dialog>,
    document.body
  )
}
