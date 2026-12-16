export interface GeoGebraCommandAPI {
  evalCommand: (command: string) => boolean
  setColor?: (object: string, red: number, green: number, blue: number) => void
  setLineThickness?: (object: string, thickness: number) => void
  setLineStyle?: (object: string, style: number) => void
  setPointSize?: (object: string, size: number) => void
  setLabelStyle?: (object: string, mode: number) => void
  setLabelVisible?: (object: string, visible: boolean) => void
  setVisible?: (object: string, visible: boolean) => void
  exists?: (object: string) => boolean
}

const INTEGER_STYLES = {
  setlinestyle: { setter: 'setLineStyle', min: 0, max: 4 },
  setpointsize: { setter: 'setPointSize', min: 1, max: 9 },
  setlabelmode: { setter: 'setLabelStyle', min: 0, max: 9 },
} as const

/** Styling commands have no algebra result; apply their documented API form. */
export function runGeoGebraCommand(api: GeoGebraCommandAPI, command: string): boolean {
  // The native validator emits bracketed commands; older payloads may use parentheses.
  const call = command.replace(/^([A-Za-z]+)\s*\[([^\[\]]*)\]$/, '$1($2)')
  const thickness = call.match(/^SetLineThickness\(\s*([^,()]+)\s*,\s*(-?\d+)\s*\)$/i)
  if (thickness && api.setLineThickness) {
    const value = Number(thickness[2])
    const object = thickness[1].trim()
    if (value === -1 || (value >= 1 && value <= 13)) {
      if (api.exists && !api.exists(object)) return false
      api.setLineThickness(object, value)
      return true
    }
  }
  const color = call.match(
    /^SetColou?r\(\s*([^,()]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*\)$/i
  )
  if (color && api.setColor) {
    const rgb = color.slice(2).map(Number)
    const object = color[1].trim()
    if (rgb.every(value => Number.isFinite(value) && value >= 0 && value <= 1)) {
      if (api.exists && !api.exists(object)) return false
      api.setColor(
        object,
        Math.round(rgb[0] * 255),
        Math.round(rgb[1] * 255),
        Math.round(rgb[2] * 255)
      )
      return true
    }
  }
  const integerStyle = call.match(
    /^(SetLineStyle|SetPointSize|SetLabelMode)\(\s*([A-Za-z][A-Za-z0-9_]*)\s*,\s*(-?\d+)\s*\)$/i
  )
  if (integerStyle) {
    const [, name, object, raw] = integerStyle
    const style = INTEGER_STYLES[name.toLowerCase() as keyof typeof INTEGER_STYLES]
    const setter = api[style.setter]
    const value = Number(raw)
    if (!setter || (api.exists && !api.exists(object)) || value < style.min || value > style.max) {
      return false
    }
    setter.call(api, object, value)
    return true
  }
  const visibility = call.match(
    /^(SetLabelVisible|SetVisibleInView)\(\s*([A-Za-z][A-Za-z0-9_]*)\s*,\s*(?:(1)\s*,\s*)?(true|false)\s*\)$/i
  )
  if (visibility) {
    const [, name, object, view, flag] = visibility
    const label = name.toLowerCase() === 'setlabelvisible'
    const setter = label ? api.setLabelVisible : api.setVisible
    if (label === Boolean(view) || !setter || (api.exists && !api.exists(object))) {
      return false
    }
    setter.call(api, object, flag.toLowerCase() === 'true')
    return true
  }
  return api.evalCommand(command)
}
