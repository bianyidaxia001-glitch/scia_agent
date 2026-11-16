/**
 * 省级行政区中心点坐标（C2 GIS 散点图用）。
 *
 * ## 为什么只存点、不存边界
 *
 * 中国地图的行政边界受《地图管理条例》约束，公开使用必须使用带审图号的
 * 标准地图数据。自行绘制或从非官方渠道下载边界 GeoJSON 属违规。
 *
 * 本项目采取的做法是**完全不画边界**：只按省级中心点在地图上落散点/气泡，
 * 用于表达「哪个省的数值高」。这样：
 * - 不涉边界绘制，无需审图号；
 * - 不接任何地图服务，无 key、无外网依赖、离线可用；
 * - 读者看的是数值分布，不是行政区形状，信息不损失。
 *
 * 界面上必须明确写「本图不含行政边界」，避免被当成标准地图使用。
 *
 * ## 坐标约定
 *
 * WGS-84 经纬度（十进制）。因为不叠底图，与 GCJ-02 之间几百米的偏移
 * 对散点位置没有任何影响，不做出这个换算，也**不要**在别处把它当地图底图坐标用。
 *
 * 坐标为省级行政中心的近似位置（省会/首府/直辖市驻地）。
 * 港澳台按国家行政区划列入。
 */

export interface ProvinceCenter {
  name: string;
  lng: number;
  lat: number;
}

export const PROVINCE_CENTERS: ProvinceCenter[] = [
  { name: "北京", lng: 116.407, lat: 39.904 },
  { name: "天津", lng: 117.201, lat: 39.085 },
  { name: "河北", lng: 114.502, lat: 38.045 },
  { name: "山西", lng: 112.549, lat: 37.857 },
  { name: "内蒙古", lng: 111.751, lat: 40.842 },
  { name: "辽宁", lng: 123.429, lat: 41.796 },
  { name: "吉林", lng: 125.324, lat: 43.887 },
  { name: "黑龙江", lng: 126.642, lat: 45.757 },
  { name: "上海", lng: 121.473, lat: 31.23 },
  { name: "江苏", lng: 118.767, lat: 32.041 },
  { name: "浙江", lng: 120.153, lat: 30.287 },
  { name: "安徽", lng: 117.283, lat: 31.861 },
  { name: "福建", lng: 119.306, lat: 26.075 },
  { name: "江西", lng: 115.892, lat: 28.676 },
  { name: "山东", lng: 117.0, lat: 36.675 },
  { name: "河南", lng: 113.665, lat: 34.758 },
  { name: "湖北", lng: 114.298, lat: 30.584 },
  { name: "湖南", lng: 112.982, lat: 28.194 },
  { name: "广东", lng: 113.28, lat: 23.125 },
  { name: "广西", lng: 108.32, lat: 22.824 },
  { name: "海南", lng: 110.331, lat: 20.031 },
  { name: "重庆", lng: 106.504, lat: 29.533 },
  { name: "四川", lng: 104.066, lat: 30.659 },
  { name: "贵州", lng: 106.713, lat: 26.578 },
  { name: "云南", lng: 102.712, lat: 25.04 },
  { name: "西藏", lng: 91.132, lat: 29.66 },
  { name: "陕西", lng: 108.948, lat: 34.263 },
  { name: "甘肃", lng: 103.823, lat: 36.058 },
  { name: "青海", lng: 101.778, lat: 36.617 },
  { name: "宁夏", lng: 106.278, lat: 38.466 },
  { name: "新疆", lng: 87.617, lat: 43.792 },
  { name: "台湾", lng: 121.509, lat: 25.044 },
  // 香港、澳门为中国的特别行政区
  { name: "香港", lng: 114.173, lat: 22.32 },
  { name: "澳门", lng: 113.549, lat: 22.199 },
];

/** 画布经纬度范围。留了余量，让港澳台与新疆都不贴边。 */
export const MAP_BOUNDS = { minLng: 73, maxLng: 136, minLat: 17, maxLat: 54 };

/**
 * 地理投影的纵横比（y 跨度 / x 跨度，单位都是弧度）。
 *
 * 用途：让散点在画布上**不被拉伸**。x 轴范围固定 0–1，若 y 轴也用 0–1，
 * 而容器是 16:9，那南北方向就会被压缩成原来的 0.56 倍 ——
 * 黑龙江到海南的距离看起来比实际近一大截。
 *
 * 算法：lng 跨度 73–136 = 63° = 1.0996 rad；
 *      lat 经 Mercator 后 17→54 的跨度约 0.8242 rad。
 *      比值 0.8242 / 1.0996 ≈ 0.7496。
 * 图型里用 `yAxis.max = (高/宽) / GEO_ASPECT` 抵消容器比例。
 */
export const GEO_ASPECT = (() => {
  const xSpan = ((MAP_BOUNDS.maxLng - MAP_BOUNDS.minLng) * Math.PI) / 180;
  const ySpan = mercatorY(MAP_BOUNDS.maxLat) - mercatorY(MAP_BOUNDS.minLat);
  return ySpan / xSpan;
})();

/** 按名称查坐标。查不到返回 null —— 调用方据此跳过而不是画在 (0,0)。 */
export function findCenter(name: string): ProvinceCenter | null {
  // 允许用户写「广东省」「广西壮族自治区」，去掉常见后缀再匹配
  const stripped = name
    .trim()
    .replace(/(省|市|自治区|特别行政区|维吾尔|壮族|回族|藏族|自治州)$/g, "")
    .replace(/(内蒙古|广西|宁夏|新疆|西藏)自治区/g, "$1");
  return (
    PROVINCE_CENTERS.find((item) => item.name === stripped) ??
    PROVINCE_CENTERS.find((item) => stripped.startsWith(item.name)) ??
    PROVINCE_CENTERS.find((item) => name.includes(item.name)) ??
    null
  );
}

/**
 * Web Mercator 的 y 分量。
 *
 * 不用线性映射是因为那样高纬度会被压扁：中国的纬度跨 17°–54°，
 * 线性映射下黑龙江与海南的视觉面积比例失真明显。Mercator 是
 * 网络地图的通用做法，看起来符合直觉。
 */
export function mercatorY(lat: number): number {
  const clamped = Math.max(-85, Math.min(85, lat));
  return Math.log(Math.tan(Math.PI / 4 + (clamped * Math.PI) / 360));
}

/**
 * 经纬度 → 画布相对坐标（0–1）。
 *
 * **v 的语义**：0 = 最南（纬度 minLat），1 = 最北（maxLat）。
 * 之所以不用「屏幕坐标（0 在顶部）」，是因为这个值要直接喂给 ECharts
 * 的数值 y 轴，而 y 轴值越大越靠上。用屏幕坐标就得在调用处再翻一次，
 * 翻两次和翻零次长得一模一样，实测因此把南北画反过一版
 * （新疆跑到最下面、北京跑到西藏下面）。
 *
 * u 无此问题（x 轴值越大越靠右，与经度一致）。
 */
export function projectToUnit(lng: number, lat: number): { u: number; v: number } {
  const { minLng, maxLng, minLat, maxLat } = MAP_BOUNDS;
  const u = (lng - minLng) / (maxLng - minLng);
  const yTop = mercatorY(maxLat);
  const yBottom = mercatorY(minLat);
  const v = (mercatorY(lat) - yBottom) / (yTop - yBottom);
  return { u, v };
}
