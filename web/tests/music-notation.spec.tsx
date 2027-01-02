import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MusicNotation from '@/components/MusicNotation'

const osmd = vi.hoisted(() => ({
  load: vi.fn(),
  render: vi.fn(),
  destroy: vi.fn(),
  created: vi.fn(),
  label: vi.fn(),
}))
vi.mock('opensheetmusicdisplay', () => ({
  ChordSymbolEnum: new Proxy({}, { get: (_target, key) => String(key) }),
  OpenSheetMusicDisplay: class {
    EngravingRules = { setChordSymbolLabelText: osmd.label }
    load = osmd.load
    render = osmd.render
    destroy = osmd.destroy
    constructor(container: HTMLElement, options: unknown) {
      osmd.created(container, options)
    }
  },
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (value: string) => value }),
}))

describe('MusicNotation', () => {
  beforeEach(() => {
    osmd.load.mockReset().mockResolvedValue(undefined)
    osmd.render.mockReset()
    osmd.destroy.mockReset()
    osmd.created.mockReset()
  })

  it('draws a chord chart as MusicXML and releases the renderer', async () => {
    const { unmount } = render(<MusicNotation format="chords" source={'D- | G7 | C∆ | %'} />)
    await waitFor(() => expect(osmd.render).toHaveBeenCalledTimes(1))
    const xml = osmd.load.mock.calls[0][0] as string
    expect(xml.match(/<harmony>/g)).toHaveLength(3)
    expect(xml.match(/<measure /g)).toHaveLength(4)
    expect(osmd.label).toHaveBeenCalledWith('minor', '-')
    expect(osmd.label).toHaveBeenCalledWith('majorseventh', '∆')
    unmount()
    expect(osmd.destroy).toHaveBeenCalledTimes(1)
  })

  it('passes MusicXML through unchanged', async () => {
    const xml = '<score-partwise version="4.0"></score-partwise>'
    render(<MusicNotation format="musicxml" source={`\n${xml}\n`} />)
    await waitFor(() => expect(osmd.load).toHaveBeenCalledWith(xml))
  })

  it('reports an unreadable chord without calling the renderer', async () => {
    render(<MusicNotation format="chords" source={'D- | H7'} />)
    expect(await screen.findByText(/"H7" is not a chord symbol/)).toBeInTheDocument()
    expect(osmd.created).not.toHaveBeenCalled()
  })

  it("shows the renderer's error and the source", async () => {
    osmd.load.mockRejectedValue(new Error('Invalid MusicXML'))
    render(<MusicNotation format="musicxml" source="<nope/>" />)
    expect(await screen.findByText('Invalid MusicXML')).toBeInTheDocument()
    expect(screen.getByText('<nope/>')).toBeInTheDocument()
  })
})

describe('MusicNotation recovery', () => {
  it('draws a corrected source after an error', async () => {
    osmd.load.mockReset().mockImplementation(async (xml: string) => {
      if (xml === '<nope/>') throw new Error('Invalid MusicXML')
    })
    osmd.render.mockReset()
    const fixed = '<score-partwise version="4.0"></score-partwise>'
    const { rerender } = render(<MusicNotation format="musicxml" source="<nope/>" />)
    await screen.findByText('Invalid MusicXML')
    rerender(<MusicNotation format="musicxml" source={fixed} />)
    await waitFor(() => expect(osmd.render).toHaveBeenCalledTimes(1))
    expect(screen.queryByText('Invalid MusicXML')).not.toBeInTheDocument()
  })
})
