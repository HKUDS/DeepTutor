import { describe, expect, it } from 'vitest'
import { isPredominantlyChinese, readCaptionFile, splitCaptionTranslation } from '@/app/(shell)/(workspace)/learning/language/listening/caption-file'
import { formatCaptionOffset, normalizeCaptionOffset, shiftCaptionCues } from '@/app/(shell)/(workspace)/learning/language/listening/caption-timing'

describe('listening caption file import', () => {
  it('reads WebVTT cue IDs, time ranges, settings, and multiline payloads', async () => {
    const contents = [
      '\ufeffWEBVTT sample',
      'Kind: captions',
      '',
      'NOTE',
      '00:00.000 --> 00:00.500',
      'This block is a comment.',
      '',
      'STYLE',
      '::cue { color: white; }',
      '',
      'second',
      '01:00:04.500 --> 01:00:08.250 align:start',
      'Later.',
      '',
      '00:01.125 --> 00:02.250',
      '<v Narrator>Listen &amp; repeat.</v>',
      '<i>One more time.</i>',
    ].join('\r\n')

    await expect(readCaptionFile(new File([contents], 'lecture.VTT'))).resolves.toEqual([
      { start_seconds: 1.125, end_seconds: 2.25, text: 'Listen & repeat.\nOne more time.' },
      { start_seconds: 3604.5, end_seconds: 3608.25, text: 'Later.' },
    ])
  })

  it('reads UTF-16 SRT from a BOM and skips invalid time ranges', async () => {
    const contents = '\ufeff1\r\n00:00:05,750 --> 00:00:07,125\r\n<i>你好</i>\r\nHello.\r\n\r\n'
      + '2\r\n00:00:09,000 --> 00:00:08,000\r\nInvalid.\r\n'
    const bytes = Uint8Array.from(Buffer.from(contents, 'utf16le'))

    await expect(readCaptionFile(new File([bytes], 'dialogue.srt'))).resolves.toEqual([
      { start_seconds: 5.75, end_seconds: 7.125, text: '你好\nHello.' },
    ])
  })

  it.each([
    ['missing-header.vtt', '00:01.000 --> 00:02.000\nNo header'],
    ['empty.srt', ''],
    ['unsupported.ass', '1\n00:00:01,000 --> 00:00:02,000\nA valid SRT cue'],
  ])('rejects an unsupported or unreadable file %s', async (name, content) => {
    await expect(readCaptionFile(new File([content], name))).rejects.toThrow()
  })
})

describe('listening caption translation display', () => {
  it('keeps wrapped source lines together and separates a following translation', () => {
    expect(splitCaptionTranslation("Today's vlog is coming at you\nfrom Guam.\n今天的vlog是我在关岛拍的。")).toEqual({
      original: "Today's vlog is coming at you\nfrom Guam.",
      translation: '今天的vlog是我在关岛拍的。',
    })
  })

  it.each([
    'Listen and repeat.',
    'Listen and repeat.\nOne more time.',
    'He said 你好.\nThen he smiled.',
    'Hello.\n你好。\nHow are you?',
  ])('preserves captions that do not have a clear script boundary', text => {
    expect(splitCaptionTranslation(text)).toBeNull()
  })

  it('detects predominantly Chinese captions to skip unnecessary translation', () => {
    expect(isPredominantlyChinese('大家好，欢迎来到今天的播客。')).toBe(true)
    expect(isPredominantlyChinese('今天聊聊 AI 工具')).toBe(true)
    expect(isPredominantlyChinese('Hello everyone, welcome back!')).toBe(false)
    expect(isPredominantlyChinese('12345 !!!')).toBe(false)
  })
})

describe('listening caption timing offset', () => {
  it('formats and normalizes offsets without negative zero', () => {
    expect(normalizeCaptionOffset(-0)).toBe(0)
    expect(normalizeCaptionOffset(0.1 + 0.2)).toBe(0.3)
    expect(normalizeCaptionOffset(9999)).toBe(3600)
    expect(normalizeCaptionOffset(-9999)).toBe(-3600)
    expect(formatCaptionOffset(0)).toBe('0.0s')
    expect(formatCaptionOffset(-0)).toBe('0.0s')
    expect(formatCaptionOffset(0.5)).toBe('+0.5s')
    expect(formatCaptionOffset(-1.5)).toBe('-1.5s')
  })

  it('shifts cue timestamps, clamps negative values to zero, and preserves long video timestamps', () => {
    const cues = [
      { start_seconds: 0.25, end_seconds: 1.5, text: 'Intro' },
      { start_seconds: 4000, end_seconds: 4005, text: 'Long video' },
      { start_seconds: 10, text: 'Open ended' },
    ]
    expect(shiftCaptionCues(cues, 0)).toBe(cues)
    expect(shiftCaptionCues(cues, -0.5)).toEqual([
      { start_seconds: 0, end_seconds: 1, text: 'Intro' },
      { start_seconds: 3999.5, end_seconds: 4004.5, text: 'Long video' },
      { start_seconds: 9.5, end_seconds: undefined, text: 'Open ended' },
    ])
    expect(shiftCaptionCues(cues, 1.5)).toEqual([
      { start_seconds: 1.75, end_seconds: 3, text: 'Intro' },
      { start_seconds: 4001.5, end_seconds: 4006.5, text: 'Long video' },
      { start_seconds: 11.5, end_seconds: undefined, text: 'Open ended' },
    ])
  })
})
