import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { withLessonSection } from "@/components/coco/knowledge/sections";
import type { KnowledgeBase } from "@/lib/knowledge-helpers";

const api = vi.hoisted(() => ({
  fetchLessons: vi.fn(),
  runLessonStep: vi.fn(),
  fetchLessonJob: vi.fn(),
  saveLessonOptions: vi.fn(),
  saveRootSettings: vi.fn(),
  browseFolder: vi.fn(),
}));
vi.mock("@/components/coco/knowledge/lessonApi", () => api);

import LessonImport from "@/components/coco/knowledge/LessonImport";

const defaults = {
  grade: "四年级",
  source_dir: "D:/douYinGZ/剧情主题/四年级-Q10相遇问题II",
  voice: "",
  voice_root: "D:/douYinGZ/配音",
  video_dir: "D:/douYinGZ/remotion/out/四年级-Q10相遇问题II",
  tsx_dir: "D:/douYinGZ/remotion/src/l10",
  skip_missing_voice: true,
  teacher_dir: "D:/douYinGZ/剧情主题/四年级-Q10相遇问题II/教师版png",
  textbook_dir: "",
  card_patterns: "知识卡*.png;*知识点*.png",
  folder: "四年级·Q10相遇问题II",
  learner: "coco",
  practice_dir: "D:/CoCo/data/coco/练习题",
  practice_from: "",
};
const options = { ...defaults, voice: "行程问题II" };
const listing = (extra: object = {}) => ({
  lessons: [lesson],
  error: null,
  voices: ["平均数II", "行程问题II"],
  learners: ["coco", "妹妹"],
  douyin_root: "D:/douYinGZ",
  extra_path: "",
  running: null,
  ...extra,
});

const lesson = {
  key: "四年级-Q10相遇问题II",
  grade: "四年级",
  name: "Q10相遇问题II",
  options,
  defaults,
  has_teacher_png: true,
  has_card_png: true,
  has_textbook: false,
  has_video: true,
  material_labels: ["教师版", "知识卡"],
  practice_sources: ["教师版"],
  sheets: 6,
  extras: false,
  notes: 7,
  materials: 2,
  videos_ready: 6,
  in_kb: 9,
  steps: {
    notes: { state: "done", at: "12-03 14:05" },
    teacher: { state: "done", at: null },
    kb: { state: "stale", at: null },
    videos: { state: "failed", at: "12-03 14:20" },
    grant: { state: "pending", at: null },
    practice: { state: "pending", at: null },
  },
};

describe("lesson import tab", () => {
  it("sits after Files for ordinary writable knowledge bases only", () => {
    const kb = { name: "k", metadata: {} } as unknown as KnowledgeBase;
    expect(withLessonSection(["files", "add", "settings"], kb)).toEqual([
      "files",
      "lessons",
      "add",
      "settings",
    ]);
    const typed = {
      name: "k",
      metadata: { type: "kiwix" },
    } as unknown as KnowledgeBase;
    expect(withLessonSection(["kiwix", "settings"], typed)).toEqual([
      "kiwix",
      "settings",
    ]);
    const readOnly = {
      name: "k",
      metadata: {},
      read_only: true,
    } as unknown as KnowledgeBase;
    expect(withLessonSection(["files"], readOnly)).toEqual(["files"]);
  });

  it("runs a step for the chosen lesson and shows its output", async () => {
    api.fetchLessons.mockResolvedValue(listing());
    api.runLessonStep.mockResolvedValue({
      job_id: "j1",
      lesson: lesson.key,
      step: "kb",
      state: "running",
      lines: ["$ update_kb.py"],
      next: 1,
    });
    api.fetchLessonJob.mockResolvedValue({
      job_id: "j1",
      lesson: lesson.key,
      step: "kb",
      state: "done",
      lines: ["✓ 知识库已更新"],
      next: 2,
    });

    render(<LessonImport kbName="四年级数学思维" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: lesson.key },
    });
    expect(screen.getByText(/配音名：行程问题II · 开通给：coco/)).toBeTruthy();
    fireEvent.click(screen.getByText("导入参数"));
    expect((screen.getByLabelText("配音名") as HTMLSelectElement).value).toBe(
      "行程问题II",
    );
    fireEvent.change(screen.getByLabelText("开通给"), {
      target: { value: "妹妹" },
    });
    expect(screen.getByText("知识库里 9 个文件")).toBeTruthy();

    const kbStep = screen.getByText("更新知识库").closest("li") as HTMLElement;
    fireEvent.click(kbStep.querySelector("button") as HTMLButtonElement);

    await waitFor(() =>
      expect(api.runLessonStep).toHaveBeenCalledWith({
        kb: "四年级数学思维",
        lesson: lesson.key,
        step: "kb",
        options: { ...options, learner: "妹妹" },
        force: false,
      }),
    );
    await waitFor(
      () =>
        expect(screen.getByTestId("coco-lesson-log").textContent).toContain(
          "✓ 知识库已更新",
        ),
      { timeout: 3000 },
    );
    expect(screen.getByTestId("coco-lesson-log").textContent).toContain(
      "$ update_kb.py",
    );
    expect(api.fetchLessonJob).toHaveBeenCalledWith("j1", 1);
    await waitFor(() => expect(api.fetchLessons).toHaveBeenCalledTimes(2));
  });

  it("shows why a step could not start", async () => {
    api.fetchLessons.mockResolvedValue(listing());
    api.runLessonStep.mockRejectedValue(
      new Error("「四年级-Q11平均数II」的「kb」还在运行"),
    );
    render(<LessonImport kbName="k" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: lesson.key },
    });
    fireEvent.click(screen.getAllByText("运行")[0]);
    expect(
      await screen.findByText("「四年级-Q11平均数II」的「kb」还在运行"),
    ).toBeTruthy();
  });
});

describe("lesson job polling", () => {
  it("keeps polling after a failed request", async () => {
    api.fetchLessons.mockResolvedValue(
      listing({
        running: {
          job_id: "j2",
          lesson: "四年级-Q11平均数II",
          step: "kb",
          state: "running",
          lines: ["开始"],
          next: 1,
        },
      }),
    );
    api.fetchLessonJob.mockReset();
    api.fetchLessonJob
      .mockRejectedValueOnce(new Error("网络断了"))
      .mockResolvedValueOnce({
        job_id: "j2",
        lesson: "四年级-Q11平均数II",
        step: "kb",
        state: "done",
        lines: ["✓ 好了"],
        next: 2,
      });
    render(<LessonImport kbName="k" />);
    await waitFor(
      () =>
        expect(screen.getByTestId("coco-lesson-log").textContent).toContain(
          "✓ 好了",
        ),
      { timeout: 4000 },
    );
    expect(screen.getByTestId("coco-lesson-log").textContent).toContain("开始");
    expect(api.fetchLessonJob).toHaveBeenNthCalledWith(2, "j2", 1);
  });
});

describe("lesson import settings", () => {
  it("shows a missing material root and lets it be saved", async () => {
    api.fetchLessons.mockResolvedValue(
      listing({ lessons: [], error: "资料根目录下找不到「剧情主题」" }),
    );
    api.saveRootSettings.mockResolvedValue({
      douyin_root: "E:/资料",
      extra_path: "",
    });
    render(<LessonImport kbName="k" />);
    expect(
      await screen.findByText("资料根目录下找不到「剧情主题」"),
    ).toBeTruthy();
    fireEvent.change(screen.getByLabelText("资料根目录"), {
      target: { value: "E:/资料" },
    });
    fireEvent.click(screen.getByText("保存"));
    await waitFor(() =>
      expect(api.saveRootSettings).toHaveBeenCalledWith("E:/资料", ""),
    );
  });

  it("browses folders and restores a default", async () => {
    api.fetchLessons.mockResolvedValue(listing());
    api.browseFolder.mockImplementation(async (path: string) =>
      path === "D:/douYinGZ/配音"
        ? { path, parent: "D:/douYinGZ", dirs: [] }
        : {
            path: "D:/douYinGZ",
            parent: "D://",
            dirs: ["D:/douYinGZ/配音", "D:/douYinGZ/remotion"],
          },
    );
    render(<LessonImport kbName="k" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: lesson.key },
    });
    fireEvent.click(screen.getByText("导入参数"));
    const video = screen.getByLabelText("成片目录") as HTMLInputElement;
    fireEvent.change(video, { target: { value: "E:/成片" } });
    const row = video.closest("label") as HTMLElement;
    fireEvent.click(within(row).getByText("恢复默认"));
    expect((screen.getByLabelText("成片目录") as HTMLInputElement).value).toBe(
      defaults.video_dir,
    );

    const voiceRow = (screen.getByLabelText("配音目录") as HTMLElement).closest(
      "label",
    ) as HTMLElement;
    api.browseFolder.mockClear();
    fireEvent.click(within(voiceRow).getByText("浏览"));
    const picker = await screen.findByTestId("coco-folder-picker");
    expect(api.browseFolder).toHaveBeenCalledWith(defaults.voice_root, false);
    fireEvent.click(within(picker).getByText("上一级"));
    fireEvent.click(await within(picker).findByText("remotion"));
    await waitFor(() =>
      expect(api.browseFolder).toHaveBeenLastCalledWith(
        "D:/douYinGZ/remotion",
        false,
      ),
    );
  });
});

describe("lesson step icons", () => {
  it("marks done, stale, failed, pending and the running step", async () => {
    api.fetchLessons.mockResolvedValue(listing());
    api.runLessonStep.mockResolvedValue({
      job_id: "j9",
      lesson: lesson.key,
      step: "grant",
      state: "running",
      lines: [],
      next: 0,
    });
    api.fetchLessonJob.mockReset();
    api.fetchLessonJob.mockImplementation(() => new Promise(() => {}));
    render(<LessonImport kbName="k" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: lesson.key },
    });
    const state = (step: string) =>
      screen.getByTestId(`coco-step-${step}`).getAttribute("data-state");
    expect([
      state("notes"),
      state("kb"),
      state("videos"),
      state("grant"),
    ]).toEqual(["done", "stale", "failed", "pending"]);
    expect(screen.getByText("已完成 · 12-03 14:05")).toBeTruthy();
    expect(screen.getByText("前面的内容有更新，建议再运行一次")).toBeTruthy();
    fireEvent.click(
      within(screen.getByTestId("coco-step-grant")).getByRole("button"),
    );
    await waitFor(() => expect(state("grant")).toBe("running"));
    expect(screen.getByLabelText("正在运行")).toBeTruthy();
  });
});

describe("lesson grade", () => {
  it("moves a default folder name along with the grade", async () => {
    api.fetchLessons.mockResolvedValue(listing());
    render(<LessonImport kbName="k" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: lesson.key },
    });
    fireEvent.click(screen.getByText("导入参数"));
    fireEvent.change(screen.getByLabelText("年级"), {
      target: { value: "五年级" },
    });
    expect(
      (screen.getByLabelText("资料库文件夹名") as HTMLInputElement).value,
    ).toBe("五年级·Q10相遇问题II");
    fireEvent.change(screen.getByLabelText("资料库文件夹名"), {
      target: { value: "第10讲" },
    });
    fireEvent.change(screen.getByLabelText("年级"), {
      target: { value: "四年级" },
    });
    expect(
      (screen.getByLabelText("资料库文件夹名") as HTMLInputElement).value,
    ).toBe("第10讲");
  });
});

describe("lesson without videos", () => {
  it("greys out the video steps and adds a textbook pdf", async () => {
    const textbookOnly = {
      ...lesson,
      key: "四年级-Q03数形结合",
      name: "Q03数形结合",
      sheets: 0,
      has_video: false,
      has_teacher_png: false,
      has_textbook: true,
      has_card_png: false,
      options: {
        ...defaults,
        textbook_dir: "D:/douYinGZ/剧情主题/四年级-Q03数形结合/教材版png",
      },
      defaults: {
        ...defaults,
        textbook_dir: "D:/douYinGZ/剧情主题/四年级-Q03数形结合/教材版png",
      },
      steps: {
        notes: { state: "skip", at: null },
        teacher: { state: "pending", at: null },
        kb: { state: "pending", at: null },
        videos: { state: "skip", at: null },
        grant: { state: "skip", at: null },
        practice: { state: "pending", at: null },
      },
    };
    api.fetchLessons.mockResolvedValue(listing({ lessons: [textbookOnly] }));
    api.browseFolder.mockResolvedValue({
      path: "D:/douYinGZ/剧情主题/四年级-Q03数形结合",
      parent: "D:/douYinGZ/剧情主题",
      dirs: [],
      files: ["D:/douYinGZ/剧情主题/四年级-Q03数形结合/教材.pdf"],
    });
    render(<LessonImport kbName="k" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: textbookOnly.key },
    });
    expect(screen.getByText("没有视频，只整理资料")).toBeTruthy();
    expect(screen.getByText("资料：教材")).toBeTruthy();
    for (const step of ["notes", "videos", "grant"]) {
      const row = screen.getByTestId(`coco-step-${step}`);
      expect(row.getAttribute("data-state")).toBe("skip");
      expect(
        (within(row).getByRole("button") as HTMLButtonElement).disabled,
      ).toBe(true);
    }
    expect(screen.getAllByText("这一讲没有视频，不需要这一步")).toHaveLength(3);

    fireEvent.click(screen.getByText("导入参数"));
    const textbook = screen.getByLabelText("教材资料") as HTMLInputElement;
    fireEvent.click(
      within(textbook.closest("label") as HTMLElement).getByText("浏览"),
    );
    await waitFor(() =>
      expect(api.browseFolder).toHaveBeenCalledWith(
        "D:/douYinGZ/剧情主题/四年级-Q03数形结合/教材版png",
        true,
      ),
    );
    fireEvent.click(await screen.findByText("教材.pdf"));
    expect((screen.getByLabelText("教材资料") as HTMLInputElement).value).toBe(
      "D:/douYinGZ/剧情主题/四年级-Q03数形结合/教材版png;D:/douYinGZ/剧情主题/四年级-Q03数形结合/教材.pdf",
    );
  });
});

describe("practice source", () => {
  it("chooses which 整理稿 the practice questions come from", async () => {
    api.fetchLessons.mockResolvedValue(
      listing({
        lessons: [
          {
            ...lesson,
            material_labels: ["教材版", "练习册", "拓展题"],
            practice_sources: ["练习册"],
          },
        ],
      }),
    );
    api.runLessonStep.mockReset();
    api.runLessonStep.mockImplementation(() => new Promise(() => {}));
    render(<LessonImport kbName="k" />);
    fireEvent.change(await screen.findByLabelText("选择讲次"), {
      target: { value: lesson.key },
    });
    fireEvent.click(screen.getByText("导入参数"));
    const box = screen.getByTestId("coco-practice-from");
    expect(
      within(box).getByText("自动（练习册）").getAttribute("aria-pressed"),
    ).toBe("true");
    fireEvent.click(within(box).getByText("练习册"));
    fireEvent.click(within(box).getByText("拓展题"));
    expect(
      within(box).getByText("自动（练习册）").getAttribute("aria-pressed"),
    ).toBe("false");
    fireEvent.click(
      within(screen.getByTestId("coco-step-practice")).getByRole("button"),
    );
    await waitFor(() => expect(api.runLessonStep).toHaveBeenCalled());
    expect(api.runLessonStep.mock.calls[0][0].options.practice_from).toBe(
      "练习册;拓展题",
    );
  });
});
