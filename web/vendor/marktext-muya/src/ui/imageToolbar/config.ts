import middleIcon from '../../assets/icons/align_center/2.png';
import leftIcon from '../../assets/icons/align_left/2.png';
import rightIcon from '../../assets/icons/align_right/2.png';
import deleteIcon from '../../assets/icons/image_delete/2.png';
import editIcon from '../../assets/icons/imageEdit/2.png';
import inlineIcon from '../../assets/icons/inline_image/2.png';
import { resolveAssetUrl } from '../../utils/asset';

const icons = [
    {
        type: 'edit',
        tooltip: 'Edit Image',
        icon: resolveAssetUrl(editIcon),
    },
    {
        type: 'inline',
        tooltip: 'Inline Image',
        icon: resolveAssetUrl(inlineIcon),
    },
    {
        type: 'left',
        tooltip: 'Align Left',
        icon: resolveAssetUrl(leftIcon),
    },
    {
        type: 'center',
        tooltip: 'Align Center',
        icon: resolveAssetUrl(middleIcon),
    },
    {
        type: 'right',
        tooltip: 'Align Right',
        icon: resolveAssetUrl(rightIcon),
    },
    {
        type: 'delete',
        tooltip: 'Remove Image',
        icon: resolveAssetUrl(deleteIcon),
    },
];

export default icons;

export type Icon = typeof icons[number];
