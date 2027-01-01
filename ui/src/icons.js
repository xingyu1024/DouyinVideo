/**
 * 语义名 → 图标组件。
 *
 * 业务页只写 `<AppIcon name="download" />`，不直接 import `@vicons` ——
 * 一来避免同一件事在一处叫 download、另一处叫 CloudDownloadOutline，
 * 二来将来换图标集只需要改这一个文件。
 */

import {
  AlbumsOutline,
  ArrowBackOutline,
  BookmarkOutline,
  BugOutline,
  CheckmarkOutline,
  ChevronDownOutline,
  ChevronForwardOutline,
  CloseOutline,
  CloudDownloadOutline,
  ColorPaletteOutline,
  ContractOutline,
  CopyOutline,
  CreateOutline,
  DocumentsOutline,
  ExpandOutline,
  EyeOutline,
  FolderOpenOutline,
  FolderOutline,
  FunnelOutline,
  GlobeOutline,
  GridOutline,
  HeartOutline,
  HomeOutline,
  ImageOutline,
  InformationCircleOutline,
  KeyOutline,
  LinkOutline,
  ListOutline,
  MoonOutline,
  PlayOutline,
  RefreshOutline,
  RemoveOutline,
  SaveOutline,
  ScanOutline,
  SearchOutline,
  ServerOutline,
  SettingsOutline,
  SquareOutline,
  SunnyOutline,
  TerminalOutline,
  TimeOutline,
  TrashOutline,
  WarningOutline,
} from "@vicons/ionicons5";

export const icons = {
  // 导航
  home: HomeOutline,
  list: ListOutline,
  history: TimeOutline,
  settings: SettingsOutline,
  // 媒体库：四宫格，一眼区别于「图集」（album 是相册）、「封面」（image 是单张）
  gallery: GridOutline,
  // 动作
  download: CloudDownloadOutline,
  play: PlayOutline,
  search: SearchOutline,
  refresh: RefreshOutline,
  openFolder: FolderOpenOutline,
  folder: FolderOutline,
  edit: CreateOutline,
  delete: TrashOutline,
  copy: CopyOutline,
  save: SaveOutline,
  back: ArrowBackOutline,
  filter: FunnelOutline,
  view: EyeOutline,
  // 状态与语义
  like: HeartOutline,
  favorite: BookmarkOutline,
  link: LinkOutline,
  // 排队的「等」：任务条角标与事前预告共用这一枚时钟（原先只登记了 history，
  // 写 name="time" 的地方会静默回退成 info 图标，见 AppIcon 的兜底）
  time: TimeOutline,
  key: KeyOutline,
  check: CheckmarkOutline,
  warning: WarningOutline,
  info: InformationCircleOutline,
  globe: GlobeOutline,
  terminal: TerminalOutline,
  bug: BugOutline,
  album: AlbumsOutline,
  image: ImageOutline,
  docs: DocumentsOutline,
  server: ServerOutline,
  theme: ColorPaletteOutline,
  moon: MoonOutline,
  sun: SunnyOutline,
  // 窗口按钮
  minimize: RemoveOutline,
  maximize: SquareOutline,
  close: CloseOutline,
  // 抽屉放大 / 还原
  expand: ExpandOutline,
  contract: ContractOutline,
  // 浏览器全屏占满抽屉 / 退出
  fullscreen: ScanOutline,
  exitFullscreen: ContractOutline,
  // 方向
  chevronDown: ChevronDownOutline,
  chevronRight: ChevronForwardOutline,
};

export default icons;
