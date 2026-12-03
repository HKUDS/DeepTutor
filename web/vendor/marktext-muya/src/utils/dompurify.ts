import type { Config } from 'dompurify';
import DOMPurify from 'dompurify';

const purifier = typeof window !== 'undefined' ? DOMPurify(window) : null;

const sanitize: typeof DOMPurify.sanitize = ((...args: Parameters<typeof DOMPurify.sanitize>) => {
    if (!purifier)
        return typeof args[0] === 'string' ? args[0] : '';
    return purifier.sanitize(...args);
}) as typeof DOMPurify.sanitize;

const isValidAttribute: typeof DOMPurify.isValidAttribute = (tag, attr, value) => {
    if (!purifier)
        return false;
    return purifier.isValidAttribute(tag, attr, value);
};

export { Config, isValidAttribute };

export default sanitize;
