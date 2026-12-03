import DeleteIcon from '../../assets/icons/delete/2.png';
import EditIcon from '../../assets/icons/edit.png';
import { resolveAssetUrl } from '../../utils/asset';

export default [
    {
        type: 'edit',
        tooltip: 'edit',
        icon: resolveAssetUrl(EditIcon),
    },
    {
        type: 'delete',
        tooltip: 'delete block',
        icon: resolveAssetUrl(DeleteIcon),
    },
];
