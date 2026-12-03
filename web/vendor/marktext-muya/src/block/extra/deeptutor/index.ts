import type { Muya } from '../../../muya';
import type { IDeepTutorBlockMeta, IDeepTutorBlockState } from '../../../state/types';
import type { TBlockPath } from '../../types';
import * as json1 from 'ot-json1';
import { asDoc } from '../../../state';
import Parent from '../../base/parent';

export type IDeepTutorBlockPayload = Record<string, unknown>;

export interface IDeepTutorBlockSlot {
    portalId: string;
    blockId: string;
    payload: IDeepTutorBlockPayload | null;
    rawText: string;
    domNode: HTMLElement;
}

let portalSequence = 0;
let fallbackBlockSequence = 0;

function nextPortalId(): string {
    portalSequence += 1;
    return `dt-portal-${portalSequence}`;
}

export function parseDeepTutorBlockJson(text: string): IDeepTutorBlockPayload | null {
    const trimmed = text.trim();
    if (!trimmed)
        return null;
    try {
        const parsed: unknown = JSON.parse(trimmed);
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed))
            return parsed as IDeepTutorBlockPayload;
        return null;
    }
    catch {
        return null;
    }
}

export function resolveDeepTutorBlockId(
    payload: IDeepTutorBlockPayload | null,
    meta?: Partial<IDeepTutorBlockMeta>,
): string {
    if (payload && typeof payload.id === 'string' && payload.id.trim())
        return payload.id.trim();
    if (payload && typeof payload.blockId === 'string' && payload.blockId.trim())
        return payload.blockId.trim();
    if (meta && typeof meta.blockId === 'string' && meta.blockId.trim())
        return meta.blockId.trim();
    fallbackBlockSequence += 1;
    return `dt-block-${fallbackBlockSequence}`;
}

interface ISyncState {
    scheduled: boolean;
    lastHadSlots: boolean;
}

const syncStateByMuya = new WeakMap<Muya, ISyncState>();

function getSyncState(muya: Muya): ISyncState {
    let state = syncStateByMuya.get(muya);
    if (!state) {
        state = { scheduled: false, lastHadSlots: false };
        syncStateByMuya.set(muya, state);
    }
    return state;
}

export function collectDeepTutorBlockSlots(muya: Muya): IDeepTutorBlockSlot[] {
    const scrollPage = muya.editor?.scrollPage;
    if (!scrollPage)
        return [];

    const slots: IDeepTutorBlockSlot[] = [];
    scrollPage.breadthFirstTraverse((node) => {
        if (node instanceof DeepTutorBlock && node.domNode)
            slots.push(node.toSlot());
    });
    return slots;
}

export function flushDeepTutorBlocksSync(muya: Muya, force = false): void {
    const state = getSyncState(muya);
    state.scheduled = false;
    if (muya.isDestroyed) {
        if (state.lastHadSlots) {
            state.lastHadSlots = false;
            muya.eventCenter.emit('deeptutor-blocks-change', []);
        }
        return;
    }

    const slots = collectDeepTutorBlockSlots(muya);
    if (force || slots.length > 0 || state.lastHadSlots) {
        state.lastHadSlots = slots.length > 0;
        muya.eventCenter.emit('deeptutor-blocks-change', slots);
    }
}

export function scheduleDeepTutorBlocksSync(muya: Muya): void {
    const state = getSyncState(muya);
    if (state.scheduled)
        return;
    state.scheduled = true;
    queueMicrotask(() => {
        flushDeepTutorBlocksSync(muya);
    });
}

class DeepTutorBlock extends Parent {
    static override blockName = 'deeptutor-block';

    public meta: IDeepTutorBlockMeta;
    public text: string;
    public readonly portalId: string;
    public payload: IDeepTutorBlockPayload | null;

    static create(muya: Muya, state: IDeepTutorBlockState) {
        const block = new DeepTutorBlock(muya, state);
        scheduleDeepTutorBlocksSync(muya);
        return block;
    }

    override get path(): TBlockPath {
        const { path: pPath } = this.parent!;
        const offset = this.parent!.offset(this);

        return [...pPath, offset];
    }

    constructor(muya: Muya, state: IDeepTutorBlockState) {
        super(muya);
        this.tagName = 'figure';
        this.classList = ['mu-deeptutor-block'];
        this.text = (state.text ?? '').trim();
        this.payload = parseDeepTutorBlockJson(this.text);
        this.portalId = nextPortalId();
        const blockId = resolveDeepTutorBlockId(this.payload, state.meta);
        this.meta = {
            blockId,
            portalId: this.portalId,
            ...(typeof this.payload?.type === 'string'
                ? { blockType: this.payload.type }
                : state.meta?.blockType
                    ? { blockType: state.meta.blockType }
                    : {}),
        };
        this.attributes = {
            contenteditable: 'false',
        };
        this.datasets = {
            noteBlockId: blockId,
            dtPortalId: this.portalId,
        };
        this.createDomNode();
    }

    queryBlock(_path: TBlockPath) {
        return this;
    }

    toSlot(): IDeepTutorBlockSlot {
        return {
            portalId: this.portalId,
            blockId: this.meta.blockId,
            payload: this.payload,
            rawText: this.text,
            domNode: this.domNode!,
        };
    }

    updateBlockState(
        nextTextOrPayload: string | IDeepTutorBlockPayload,
        source: 'user' | 'api' = 'user',
    ): void {
        const oldState = this.getState();
        const nextText = typeof nextTextOrPayload === 'string'
            ? nextTextOrPayload.trim()
            : JSON.stringify(nextTextOrPayload);
        const nextPayload = typeof nextTextOrPayload === 'string'
            ? parseDeepTutorBlockJson(nextText)
            : nextTextOrPayload;
        const nextBlockId = resolveDeepTutorBlockId(nextPayload, this.meta);

        this.text = nextText;
        this.payload = nextPayload;
        this.meta = {
            blockId: nextBlockId,
            portalId: this.portalId,
            ...(typeof nextPayload?.type === 'string' ? { blockType: nextPayload.type } : {}),
        };
        if (this.domNode) {
            this.domNode.dataset.noteBlockId = nextBlockId;
            this.domNode.dataset.dtPortalId = this.portalId;
        }

        if (this.parent) {
            const newState = this.getState();
            const op = json1.replaceOp(
                this.getJsonPath(),
                asDoc(oldState),
                asDoc(newState),
            );
            this.jsonState.dispatch(op, source);
        }

        scheduleDeepTutorBlocksSync(this.muya);
    }

    override remove(source = 'user') {
        const muya = this.muya;
        super.remove(source);
        scheduleDeepTutorBlocksSync(muya);
        return this;
    }

    override getState(): IDeepTutorBlockState {
        return {
            name: 'deeptutor-block',
            meta: {
                blockId: this.meta.blockId,
                ...(this.meta.blockType ? { blockType: this.meta.blockType } : {}),
            },
            text: this.text,
        };
    }
}

export { DeepTutorBlock };
export default DeepTutorBlock;
