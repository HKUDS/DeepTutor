import alignCenterIcon from '../../assets/icons/align_center/2.png';
import alignLeftIcon from '../../assets/icons/align_left/2.png';
import alignRightIcon from '../../assets/icons/align_right/2.png';
import insertLeftIcon from '../../assets/icons/table_column/table-column-plus-left.png';
import insertRightIcon from '../../assets/icons/table_column/table-column-plus-right.png';
import removeColumnIcon from '../../assets/icons/table_column/table-column-remove.png';
import { resolveAssetUrl } from '../../utils/asset';

const icons = [
    {
        type: 'left',
        tooltip: 'Align Left',
        icon: resolveAssetUrl(alignLeftIcon),
    },
    {
        type: 'center',
        tooltip: 'Align Center',
        icon: resolveAssetUrl(alignCenterIcon),
    },
    {
        type: 'right',
        tooltip: 'Align Right',
        icon: resolveAssetUrl(alignRightIcon),
    },
    {
        type: 'insert left',
        tooltip: 'Insert Column left',
        icon: resolveAssetUrl(insertLeftIcon),
    },
    {
        type: 'insert right',
        tooltip: 'Insert Column right',
        icon: resolveAssetUrl(insertRightIcon),
    },
    {
        type: 'remove',
        tooltip: 'Remove Column',
        icon: resolveAssetUrl(removeColumnIcon),
    },
];

export type TableColumnToolIcon = typeof icons[number];

export default icons;
