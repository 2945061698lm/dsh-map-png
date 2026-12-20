/**
 * dsh-map-png — local, pure-Python map-plate renderer for DeepSeek Harness.
 *
 * The Host half only registers two model-callable tools and a short skill.
 * All data stay on this machine: the Node layer writes a tiny request JSON and
 * runs the bundled Python engine with the user's normal Python interpreter.
 */
import { spawn } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ENGINE = join(HERE, 'engine', 'map_engine.py')

export const name = 'dsh-map-png'
export const inject = ['tools']

function absolute(p) {
  return isAbsolute(p) ? p : resolve(p)
}

function pythonCandidates() {
  const out = []
  if (process.env.PNGMAP_PYTHON) out.push(process.env.PNGMAP_PYTHON)
  const home = process.env.USERPROFILE || ''
  if (home) {
    for (const v of ['Python313', 'Python312', 'Python311', 'Python310']) {
      out.push(join(home, 'AppData', 'Local', 'Programs', 'Python', v, 'python.exe'))
    }
  }
  return out.filter((p) => existsSync(p))
}

function runEngine(request, signal) {
  return new Promise((resolvePromise, reject) => {
    const dir = mkdtempSync(join(tmpdir(), 'dsh-map-png-'))
    const reqPath = join(dir, 'request.json')
    const resPath = join(dir, 'result.json')
    writeFileSync(reqPath, JSON.stringify(request), 'utf8')
    const pythons = pythonCandidates()
    const exe = pythons[0] || 'python'
    let child
    try {
      child = spawn(exe, ['-X', 'utf8', ENGINE, reqPath, resPath], {
        windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
        stdio: ['ignore', 'pipe', 'pipe'],
      })
    } catch (e) {
      rmSync(dir, { recursive: true, force: true })
      reject(new Error(`无法启动 Python（${exe}）：${e.message}`))
      return
    }
    let stdout = ''
    let stderr = ''
    let aborted = false
    const onAbort = () => {
      aborted = true
      try { child.kill() } catch {}
    }
    if (signal) {
      if (signal.aborted) onAbort()
      else signal.addEventListener('abort', onAbort, { once: true })
    }
    child.stdout.on('data', (b) => { stdout += b.toString('utf8') })
    child.stderr.on('data', (b) => { stderr += b.toString('utf8') })
    child.on('error', (e) => {
      if (signal) signal.removeEventListener('abort', onAbort)
      rmSync(dir, { recursive: true, force: true })
      reject(new Error(`无法启动 Python（${exe}）：${e.message}。可设置环境变量 PNGMAP_PYTHON 指向 python.exe。`))
    })
    child.on('close', (code) => {
      if (signal) signal.removeEventListener('abort', onAbort)
      let result
      try {
        if (existsSync(resPath)) result = JSON.parse(readFileSync(resPath, 'utf8'))
      } catch (e) {
        result = undefined
      } finally {
        rmSync(dir, { recursive: true, force: true })
      }
      if (aborted) {
        reject(new Error('出图已取消'))
        return
      }
      if (!result) {
        const tail = (stderr || stdout || '').trim().slice(-2500)
        reject(new Error(`出图内核没有返回结果（exit ${code}）。${tail}`))
        return
      }
      if (!result.ok) {
        // Gate returns (projection_choice_required / cartography_choice_required
        // / user_confirmation_required) carry the option lists and the
        // ready-to-show userFacingChoiceCard.  Resolve with the structured
        // payload so the model actually receives them instead of throwing
        // everything except the short error string away.
        resolvePromise(result)
        return
      }
      resolvePromise(result)
    })
  })
}

const RESULT_SCHEMA = {
  type: 'object',
  additionalProperties: true,
  properties: { ok: { type: 'boolean' } },
  required: ['ok'],
}

function textRender(_args, value) {
  return [{ type: 'text', text: JSON.stringify(value, null, 2) }]
}

const inspectTool = {
  name: 'gis_map_inspect',
  description:
    "读取本地栅格或矢量数据的信息：原坐标系（CRS）、数据范围 extent、宽高与宽高比、字段/唯一值和栅格抽样值域（min、p2、p50、p98、max）。出图前先调用它，用真实数据范围决定版面。若数据是地理坐标系（度），会返回 projectionChoiceRequired:true 和 projectionSuggestions（带 option 编号、crs、name、why、recommended）；必须先把选项交使用者选择，把选中的 crs 写进制图单，才会在内存中重投影；否则 gis_map_render 会返回 projection_choice_required。支持 .tif/.tiff/.vrt 等栅格和 .shp/.geojson/.gpkg 等矢量；路径用绝对路径。完整出图流程见 dsh-map-png 技能。 对所有数据还返回 cartographyChoiceRequired:true 和 cartographyChoices（orientation/frame/scaleBar，带 recommended），与投影选项一起组成一次性的制图方案卡；没有写 spec.cartography 时 gis_map_render 返回 cartography_choice_required。 返回还包含 userFacingChoiceCard：可直接贴给用户的中文方案卡；必须展示选项并等用户明确回复。spec 已填 crs/cartography 但缺少 userConfirmation（confirmed:true, reply:用户原话）时 render 返回 user_confirmation_required，不出图。",
  parameters: {
    type: 'object',
    properties: {
      path: { type: 'string', description: '数据文件的绝对路径（也接受相对当前目录的路径）' },
      layer: { type: 'string', description: '可选：多图层 GeoPackage 时指定图层名' },
    },
    required: ['path'],
    additionalProperties: false,
  },
  output: { schema: RESULT_SCHEMA, render: textRender },
  timeoutMs: 180000,
  isConcurrencySafe: () => true,
  async execute(args, exec) {
    return runEngine({ action: 'inspect', path: absolute(args.path), layer: args.layer }, exec.signal)
  },
}

const renderTool = {
  name: 'gis_map_render',
  description:
    "v0.6.1：新增 scaleBarStyle（数字上/下、km 单独在条形右端、按单格宽选圆整长度、四段黑白条、labelPosition）；修复 groupFurnitureBandMm。v0.6：制图方案卡 + userConfirmation 确认回执（未确认不出图）、gap 为可见空白、多图整版一次性比例尺/指北针（groupFurniture）、sharedLegends 下方/右侧按行色带、矢量 continuous 连续填色、PDF/SVG 导出。按“制图单”（figure spec JSON）用纯 Python 出 PNG。自动读取有效数据范围（投影后收紧图框，避免矩形影子空白），并按地图框短边与 decorScale 统一缩放图例/比例尺/指北针。v0.5：地理坐标不能直接悄悄出图——gis_map_inspect / gis_map_render 返回 projectionChoiceRequired 与 projectionSuggestions（编号、crs、name、why），使用者选定后把 crs 写入 spec.crs 才在内存中重投影并生成可靠比例尺。v0.4：edgePadMm 安全冗余、双线图廓、labels only/exclude/overrides 与引线。v0.3：框内自动图例、框外经纬网标注/竖排纬度、有经纬网省略指北针。v0.2：CRS 往返误差/距离自检；labels 碰撞避让。先执行 gis_map_inspect；制图单规范见 dsh-map-png 技能。",
  parameters: {
    type: 'object',
    properties: {
      specPath: { type: 'string', description: '制图单 JSON 的绝对路径。数据路径可相对制图单所在目录。' },
      outPath: { type: 'string', description: '可选：输出 PNG 的绝对路径；省略时输出到制图单同目录、同名 .png。' },
      dpi: { type: 'integer', minimum: 60, maximum: 900, description: '可选：覆盖制图单里的 canvas.dpi。预览用 120–150，成图用 300。' },
    },
    required: ['specPath'],
    additionalProperties: false,
  },
  output: { schema: RESULT_SCHEMA, render: textRender },
  timeoutMs: 300000,
  async execute(args, exec) {
    return runEngine({
      action: 'render',
      specPath: absolute(args.specPath),
      ...(args.outPath ? { outPath: absolute(args.outPath) } : {}),
      ...(args.dpi ? { dpi: args.dpi } : {}),
    }, exec.signal)
  },
}

export function apply(ctx) {
  // Registrations are owned by this plugin context; Cordis disposes them when
  // the bundle is disabled or the profile is recomposed.
  ctx.tools.register(inspectTool)
  ctx.tools.register(renderTool)

  // The skill is optional: if a minimal Host has no skills service the two
  // tools still register.  The skill file lives beside this module.
  try {
    const skills = ctx.get('skills')
    if (skills && typeof skills.register === 'function') {
      const file = join(HERE, 'skill', 'SKILL.md')
      const content = readFileSync(file, 'utf8')
      skills.register({
        name: 'dsh-map-png',
        description:
          "用本地纯 Python 出制图 PNG：制图方案卡（投影+地图形式一次确认）、共享图例、PDF/SVG 导出、按数据空白自动放置比例尺/指北针、自动排版、安全重投影、矢量标注避让。",
        whenToUse:
          '用户要把矢量/栅格数据出成一张地图、研究区图或多幅连排专题图，或提到排版太散、换色卡、出 PNG 地图时；用 gis_map_inspect 查数据，再按这里的制图单规范写 JSON 并调用 gis_map_render。',
        content,
        source: 'runtime',
        invocation: { modelInvocable: true, userInvocable: true },
        resourceBase: { kind: 'directory', path: join(HERE, 'skill') },
      })
    }
  } catch (e) {
    ctx.logger?.warn?.(`[dsh-map-png] skill registration skipped: ${e.message}`)
  }
}
