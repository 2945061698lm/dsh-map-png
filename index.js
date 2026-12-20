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
        const err = new Error(result.error || '出图内核返回失败')
        err.detail = result.trace || result.error
        reject(err)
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
    '读取本地栅格或矢量数据的信息：原坐标系（CRS）、数据范围 extent、宽高与宽高比、字段/唯一值和栅格抽样值域（min、p2、p50、p98、max）。出图前先调用它，用真实数据范围决定版面。若数据是地理坐标系（度），还会返回 projectionSuggestions（UTM、CGCS2000 高斯-克吕格、中国 Albers 等候选）；把选中的 crs 写进制图单才会重投影。支持 .tif/.tiff/.vrt 等栅格和 .shp/.geojson/.gpkg 等矢量；路径用绝对路径。完整出图流程见 dsh-map-png 技能。',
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
    '按“制图单”（figure spec JSON）用纯 Python 出 PNG。自动读取有效数据范围（投影后收紧图框，避免矩形影子空白），并按地图框短边与 decorScale 统一缩放图例/比例尺/指北针。v0.4：图框四周固定留 edgePadMm（默认 1 mm）安全冗余；默认双线图廓；矢量 labels 支持 only/exclude/overrides（点名保留、手动偏移、引线）。v0.3：有图框时图例自动进入框内空白角；经纬网度数字在框外（两侧纬度竖排），有经纬网自动省略指北针。v0.2：crs 安全重投影与往返误差/距离自检；labels 碰撞避让。先执行 gis_map_inspect；制图单规范见 dsh-map-png 技能。',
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
          '用本地纯 Python 出制图 PNG：读真实数据范围、自动排版（单幅或 m×n 连排）、图例放进框内空白、按图幅比例缩放图面附件、框外经纬网、安全重投影、矢量标注避让。',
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
