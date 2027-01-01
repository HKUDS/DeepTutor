import Svg, { Path } from 'react-native-svg';
import { useTheme } from '../theme/useTheme';
const shapes = {
  edit: 'M12 5H4v15h15v-8M10 14l1-4 8-8 3 3-8 8z',
  route: 'M4 18C1 8 22 18 19 6M4 15a3 3 0 1 0 .1 0M19 3a3 3 0 1 0 .1 0',
  chart: 'M4 20v-6m7 6V8m7 12V3',
  books: 'M3 5h5v15H3zM8 5h5v15H8zM14 6l4-1 3 14-4 1z',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  settings:
    'M20.25 10.40L22.30 10.55L22.30 13.45L20.25 13.60L18.96 16.70L20.31 18.26L18.26 20.31L16.70 18.96L13.60 20.25L13.45 22.30L10.55 22.30L10.40 20.25L7.30 18.96L5.74 20.31L3.69 18.26L5.04 16.70L3.75 13.60L1.70 13.45L1.70 10.55L3.75 10.40L5.04 7.30L3.69 5.74L5.74 3.69L7.30 5.04L10.40 3.75L10.55 1.70L13.45 1.70L13.60 3.75L16.70 5.04L18.26 3.69L20.31 5.74L18.96 7.30zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
  shield: 'M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8.5 11.5l2.5 2.5 4.5-5',
  key: 'M14 14a6 6 0 1 0-4-4l-8 8v4h4v-3h3v-3h3zM16 7h.1',
  cap: 'M2 9l10-5 10 5-10 5zM6 11v6q6 5 12 0v-6m4-2v7',
  bulb: 'M9 18c0-5-4-4-4-9a7 7 0 1 1 14 0c0 5-4 4-4 9zM10 21h4',
  down: 'M6 9l6 6 6-6',
  back: 'M15 5l-7 7 7 7',
  next: 'M9 5l7 7-7 7',
  plus: 'M12 3v18M3 12h18',
  more: 'M12 5h.1M12 12h.1M12 19h.1',
  list: 'M3 5h1m4 0h13M3 12h1m4 0h13M3 19h1m4 0h13',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  check: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7 12l3 3 7-7',
  trash: 'M3 6h18M9 3h6M6 6l1 15h10l1-15M10 10v7m4-7v7',
  document: 'M5 21V3h9l5 5v13zM14 3v6h5',
  folder: 'M2 18V5h7l3 3h9v10zM2 18l3-7h17l-2 7z',
  upload: 'M4 16v5h16v-5M12 16V3m-6 6 6-6 6 6',
  banana: 'M3 15q13 4 15-11l3 1Q22 23 5 20z',
  practice: 'M8 4H4v17h16V4h-4M8 2h8v5H8zM8 13l3 3 5-6',
};
export type StudyIconName = keyof typeof shapes;

export function StudyIcon({
  name,
  color,
  size = 21,
}: {
  name: StudyIconName;
  color?: string;
  size?: number;
}) {
  const theme = useTheme();
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24">
      <Path
        d={shapes[name]}
        fill={
          name === 'banana' && color === '#cb9217'
            ? '#ffda53'
            : name === 'folder'
            ? '#f9d9aa'
            : 'none'
        }
        stroke={color ?? theme.text}
        strokeWidth={name === 'more' ? 3.5 : name === 'banana' ? 1.1 : 1.65}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}
