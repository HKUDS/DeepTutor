import linkJumpIcon from '../../assets/icons/link_jump/2.png';
import unlinkIcon from '../../assets/icons/unlink/2.png';
import { resolveAssetUrl } from '../../utils/asset';

const icons = [
    {
        type: 'unlink',
        icon: resolveAssetUrl(unlinkIcon),
    },
    {
        type: 'jump',
        icon: resolveAssetUrl(linkJumpIcon),
    },
];

export default icons;
