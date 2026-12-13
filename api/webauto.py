#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网页自动化采集 API

基于 Playwright（同步 API）实现「可视化点选 + 自动采集」能力。

设计要点：
  - lazy import：模块顶层绝不导入 playwright，全部在方法内部按需导入，
    导入失败时返回友好错误（提示运行 pnpm run init），避免整个 app 崩溃。
  - 线程模型：Playwright 同步对象是线程亲和的，必须在创建它的同一线程里使用。
    因此：
      * 点选会话（pick）在一个独立后台线程里完整跑（启动→开浏览器→注入→等用户→关闭）；
      * 采集请求交由当前点选线程处理，调用方只等待结果
      * 主线程（pywebview 调用的方法）只做：启停线程、读写用锁保护的共享状态。
  - 浏览器内核首次使用自动下载（playwright install chromium，subprocess）。
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from api.core.context import current_context, publish_output
from api.core.web_pages import next_page, public_error, read_list
from api.core.web_tables import columns_for, export_table, has_values, prepare_table
from api.core.store import StateStore
from api.utils import api_error, api_success
from pyapp.config.config import Config


def _wa_install_command() -> List[str]:
    """Return Playwright's own Node driver command (works in source and frozen builds)."""
    from playwright._impl._driver import compute_driver_executable

    return list(compute_driver_executable()) + ['install', 'chromium']


def _wa_install_environment(host: str = '') -> Dict[str, str]:
    """Build the installer environment with the browser cache used by this app."""
    from playwright._impl._driver import get_driver_env

    env = get_driver_env()
    # Playwright's frozen transport defaults its driver environment to "0", which
    # looks beside the bundled driver under _internal. That directory is
    # read-only after installation. Keep installs and runtime detection in the
    # same per-user cache without mutating process-global environment variables.
    env['PLAYWRIGHT_BROWSERS_PATH'] = str(WebAutoTool._wa_browsers_dir())
    if host:
        env['PLAYWRIGHT_DOWNLOAD_HOST'] = host
    env.setdefault('PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT', '120000')
    return env


def _wa_install_creation_options() -> Dict[str, Any]:
    """Hide the helper console on Windows so installing Chromium is unobtrusive."""
    if sys.platform == 'win32':
        return {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
    return {}


def _wa_sanitize_install_diagnostic(value: str, limit: int = 2000) -> str:
    """Bound installer diagnostics and remove URLs that may carry credentials or tokens."""
    from urllib.parse import urlsplit

    def safe_url(match):
        try:
            parsed = urlsplit(match.group(0).rstrip('.,);'))
            return f'{parsed.scheme}://{parsed.hostname or "redacted-host"}'
        except Exception:
            return '<redacted-url>'

    text = re.sub(r'https?://[^\s\"\'<>]+', safe_url, str(value), flags=re.IGNORECASE)
    text = re.sub(r'(?i)(Bearer\s+)\S+', r'\1<redacted>', text)
    text = re.sub(r'(?i)(password|passwd|token|authorization|proxy-auth)\s*[:=]\s*[^\s,;]+', r'\1=<redacted>', text)
    return text[-max(0, limit):].strip()


def _wa_format_pick_error(error: Exception) -> str:
    """Keep actionable Chromium cache failures readable in the UI."""
    message = str(error)
    if "executable doesn't exist" in message.lower():
        return '浏览器内核文件缺失或已损坏，请重新检测并下载 Chromium 内核'
    return f'点选会话异常：{message}'

# ============================================================================
# 注入到页面的点选脚本（纯 JS）。
# 该脚本会在右上角渲染一个浮层工具条，让用户用鼠标点选：列表块/字段/翻页/详情字段。
# 所有点选结果通过 window.__ppxEvent(payload) 回调到 Python 侧。
# ============================================================================
_PICK_SCRIPT = r"""
(function () {
  function plog(m){ try { console.log('[PPXBAR] ' + m); } catch (e) {} }

  // 安装入口：document-start 注入时文档根节点可能尚未生成（documentElement 为 null），
  // 此时挂载会抛 null.appendChild。boot() 先做就绪判断，未就绪则定时自重试，直到能安全
  // 挂载为止——避免“某次注入时机太早 → 之后再无注入”导致页面跳转 / CF 验证等场景下工具条
  // 装不上或消失。只有真正进入 install() 才置 installed 标志。
  function boot() {
    plog('boot: installed=' + !!window.__ppxPickerInstalled + ' readyState=' + document.readyState + ' hasBody=' + !!document.body + ' hasDocEl=' + !!document.documentElement + ' url=' + location.href);
    if (window.__ppxPickerInstalled) {
      if (window.__ppxRenderToolbar) { try { window.__ppxRenderToolbar(); } catch (e) {} }
      return;
    }
    if (!document.documentElement) { plog('no documentElement yet -> retry in 50ms'); setTimeout(boot, 50); return; }
    install();
  }

  function install() {
    window.__ppxPickerInstalled = true;
    plog('installing at readyState=' + document.readyState + ' hasBody=' + !!document.body);

  // ----- 共享状态 -----
  var state = {
    mode: 'container',     // container | field | pagination | detailField
    container: '',         // 列表块选择器
    containerCount: 0,     // 当前选择器的实际匹配数量
    fields: [],            // [{id,name,selector,attr,sample}]
    pagination: '',        // 翻页按钮选择器
    detailFields: [],      // 详情字段
    detailLinkField: ''    // 用户进入详情时所用字段名（在字段模式点击 a 进入详情时记录）
  };
  window.__ppxState = state;
  var seq = 0;

  // ----- 样式 -----
  var style = document.createElement('style');
  style.textContent = [
    '.__ppx_hover{outline:2px solid #ff5722 !important;outline-offset:-1px !important;cursor:crosshair !important;background:rgba(255,87,34,0.08) !important;}',
    '.__ppx_match{outline:2px dashed #2196f3 !important;outline-offset:-1px !important;}',
    '#__ppx_bar{position:fixed;top:12px;right:12px;z-index:2147483647;width:300px;max-height:88vh;overflow:auto;',
    'background:#1f2329;color:#e6e6e6;font-size:12px;line-height:1.5;border-radius:10px;box-shadow:0 8px 30px rgba(0,0,0,.45);',
    'font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Microsoft YaHei",sans-serif;padding:10px;}',
    '#__ppx_bar *{box-sizing:border-box;}',
    '#__ppx_bar h4{margin:0 0 8px;font-size:13px;color:#fff;display:flex;align-items:center;justify-content:space-between;}',
    '#__ppx_bar .__ppx_btns{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;}',
    '#__ppx_bar button{flex:1 1 46%;border:0;border-radius:6px;padding:6px 4px;cursor:pointer;font-size:12px;background:#2d333b;color:#cfd3da;}',
    '#__ppx_bar button:hover{background:#3a424d;}',
    '#__ppx_bar button.__ppx_on{background:#ff5722;color:#fff;}',
    '#__ppx_bar .__ppx_done{flex:1 1 100%;background:#2e7d32;color:#fff;font-weight:600;}',
    '#__ppx_bar .__ppx_done:hover{background:#388e3c;}',
    '#__ppx_bar .__ppx_sec{margin-top:6px;border-top:1px solid #333a44;padding-top:6px;}',
    '#__ppx_bar .__ppx_item{display:flex;align-items:flex-start;gap:6px;padding:3px 0;border-bottom:1px dashed #333a44;}',
    '#__ppx_bar .__ppx_item b{color:#ffcc80;}',
    '#__ppx_bar .__ppx_item .__ppx_s{flex:1;word-break:break-all;color:#9aa4b2;}',
    '#__ppx_bar .__ppx_del{flex:0 0 auto;color:#ef5350;cursor:pointer;font-weight:700;}',
    '#__ppx_bar .__ppx_tip{color:#7f8794;margin-top:6px;font-size:11px;}'
  ].join('\n');
  (document.head || document.documentElement).appendChild(style);

  // ----- 工具：判断 class 是否“稳定”（过滤动态/状态类） -----
  function isStableClass(c) {
    if (!c) return false;
    if (c.indexOf('__ppx') === 0) return false;
    // 过滤明显动态/哈希/状态类
    if (/^(active|hover|focus|selected|current|open|show|hidden|disabled|is-|js-|has-)/i.test(c)) return false;
    if (/\d{4,}/.test(c)) return false;          // 含长数字（多半是动态）
    if (/^[a-z0-9]{8,}$/i.test(c) && /[0-9]/.test(c) && /[a-z]/i.test(c)) return false; // 哈希样式
    if (c.length > 30) return false;
    return true;
  }

  function stableClasses(el) {
    if (!el.classList) return [];
    var out = [];
    el.classList.forEach(function (c) { if (isStableClass(c)) out.push(c); });
    return out;
  }

  // ----- 工具：生成单个元素相对于父级的“片段”选择器 -----
  function segFor(el) {
    var tag = el.tagName.toLowerCase();
    var cls = stableClasses(el);
    var seg = tag;
    if (cls.length) {
      seg += '.' + cls.slice(0, 2).map(function (c) { return CSS.escape(c); }).join('.');
    }
    // 若同级存在同样匹配 seg 的兄弟，则补 nth-of-type
    var parent = el.parentElement;
    if (parent) {
      var sameTag = Array.prototype.filter.call(parent.children, function (c) {
        return c.tagName === el.tagName;
      });
      if (sameTag.length > 1) {
        // 仅当 class 不能唯一定位时才加 nth-of-type
        var matchSeg = Array.prototype.filter.call(parent.children, function (c) {
          try { return c.matches(seg); } catch (e) { return false; }
        });
        if (matchSeg.length > 1) {
          var idx = sameTag.indexOf(el) + 1;
          seg += ':nth-of-type(' + idx + ')';
        }
      }
    }
    return seg;
  }

  // ----- 工具：生成绝对 CSS 选择器（优先 id） -----
  function cssPath(el, stopAt) {
    if (!el || el.nodeType !== 1) return '';
    if (el.id && /^[a-zA-Z][\w\-]*$/.test(el.id)) {
      return '#' + CSS.escape(el.id);
    }
    var parts = [];
    var cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.documentElement) {
      if (stopAt && cur === stopAt) break;
      if (cur.id && /^[a-zA-Z][\w\-]*$/.test(cur.id)) {
        parts.unshift('#' + CSS.escape(cur.id));
        return parts.join(' > ');
      }
      parts.unshift(segFor(cur));
      cur = cur.parentElement;
    }
    return parts.join(' > ');
  }

  // ----- 工具：生成相对容器的选择器 -----
  function relativePath(el, container) {
    if (!container) return cssPath(el, null);
    var parts = [];
    var cur = el;
    while (cur && cur.nodeType === 1 && cur !== container) {
      parts.unshift(segFor(cur));
      cur = cur.parentElement;
    }
    if (cur !== container) {
      // el 不在容器内，退化为绝对路径
      return cssPath(el, null);
    }
    return parts.join(' > ');
  }

  // ----- 工具：向上寻找“与兄弟节点重复的最近祖先”作为列表块容器 -----
  function findRepeatingBlock(el) {
    var cur = el;
    var best = null;
    for (var depth = 0; cur && cur !== document.body && depth < 12; depth++, cur = cur.parentElement) {
      var parent = cur.parentElement;
      if (!parent) break;
      var seg = segFor(cur).replace(/:nth-of-type\(\d+\)/, ''); // 去掉 nth 以便匹配兄弟
      var matches;
      try {
        matches = parent.querySelectorAll(':scope > ' + seg);
      } catch (e) {
        matches = [];
      }
      if (matches && matches.length >= 2) {
        best = cur;
        // 找到第一个有重复兄弟的祖先即作为候选（最近的重复块）
        break;
      }
    }
    return best || el;
  }

  // ----- 工具：为容器生成选择器并统计匹配数 -----
  function buildContainerSelector(blockEl) {
    var parent = blockEl.parentElement;
    var seg = segFor(blockEl).replace(/:nth-of-type\(\d+\)/, '');
    var sel;
    var count = 0;
    // 优先尝试 “父绝对路径 > 子片段”
    if (parent) {
      var parentPath = cssPath(parent, null);
      sel = parentPath ? (parentPath + ' > ' + seg) : seg;
    } else {
      sel = seg;
    }
    try { count = document.querySelectorAll(sel).length; } catch (e) { count = 0; }
    if (count < 2) {
      // 退化为仅用片段全局匹配
      try {
        var c2 = document.querySelectorAll(seg).length;
        if (c2 >= 2) { sel = seg; count = c2; }
      } catch (e) {}
    }
    return { selector: sel, count: count };
  }

  // ----- 高亮匹配项 -----
  function clearMatches() {
    Array.prototype.forEach.call(document.querySelectorAll('.__ppx_match'), function (n) {
      n.classList.remove('__ppx_match');
    });
  }
  function highlightMatches(sel) {
    clearMatches();
    if (!sel) return 0;
    var n = 0;
    try {
      Array.prototype.forEach.call(document.querySelectorAll(sel), function (node) {
        node.classList.add('__ppx_match');
        n++;
      });
    } catch (e) {}
    return n;
  }

  // ----- 取样本文本/属性 -----
  function sampleOf(el, attr) {
    try {
      if (attr) return (el.getAttribute(attr) || '').trim().slice(0, 120);
      return (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 120);
    } catch (e) { return ''; }
  }

  // ----- 自动判断字段属性 -----
  function autoAttr(el) {
    var tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'href';
    if (tag === 'img') return 'src';
    return '';
  }

  // ----- 回调 Python -----
  function emit(payload) {
    try {
      if (window.__ppxEvent) {
        var r = window.__ppxEvent(payload);
        if (r && typeof r.then === 'function') { r.catch(function () {}); }
      }
    } catch (e) {}
  }

  // ----- 工具条 UI -----
  var bar = document.createElement('div');
  bar.id = '__ppx_bar';
  // 关键容器样式用 CSSOM 内联写死：el.style 走 CSSOM，不受目标站点 CSP style-src 限制，
  // 而上面注入的 <style> 标签在严格 CSP 站点可能被拦截，导致工具条丢失定位/背景而“看不见”。
  bar.style.cssText = [
    'position:fixed','top:12px','right:12px','z-index:2147483647','width:300px',
    'max-height:88vh','overflow:auto','background:#1f2329','color:#e6e6e6',
    'font-size:12px','line-height:1.5','border-radius:10px',
    'box-shadow:0 8px 30px rgba(0,0,0,.45)','padding:10px',
    'font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Microsoft YaHei,sans-serif'
  ].join(';') + ';';

  // 确保工具条 / 样式始终挂在当前文档上：
  // 1) 注入脚本在 document-start 执行时 body 尚不存在，先挂 documentElement，
  //    待 body 就绪后由定时器自动迁移过去；
  // 2) SPA 框架渲染时可能整体替换 DOM 把工具条移除，检测到脱离后复用同一节点
  //    重新挂回（节点复用，render/事件闭包不失效）。
  function ensureBar() {
    try {
      if (!style.isConnected) (document.head || document.documentElement).appendChild(style);
      var host = document.body || document.documentElement;
      if (!bar.isConnected || bar.parentNode !== host) {
        host.appendChild(bar);
        plog('ensureBar: (re)mounted under ' + (host.tagName || '?'));
      }
    } catch (e) { plog('ensureBar error: ' + e); }
  }
  ensureBar();
  window.__ppxEnsureBar = ensureBar;
  setInterval(ensureBar, 1000);
  plog('bar created: styleConnected=' + style.isConnected + ' barConnected=' + bar.isConnected);
  // 延迟一拍报告工具条的真实可见性，便于判断是“没挂上”“被 CSP 去样式”还是“被遮挡”
  setTimeout(function () {
    try {
      ensureBar();
      var r = bar.getBoundingClientRect();
      var cs = getComputedStyle(bar);
      plog('visibility check: connected=' + bar.isConnected + ' parent=' + (bar.parentNode && bar.parentNode.tagName)
        + ' rect=' + Math.round(r.left) + ',' + Math.round(r.top) + ',' + Math.round(r.width) + 'x' + Math.round(r.height)
        + ' pos=' + cs.position + ' display=' + cs.display + ' visibility=' + cs.visibility
        + ' opacity=' + cs.opacity + ' zIndex=' + cs.zIndex);
    } catch (e) { plog('visibility check error: ' + e); }
  }, 800);

  var MODE_LABELS = {
    container: '①选列表块',
    field: '②选字段',
    pagination: '③选翻页按钮',
    detailField: '④选详情字段(可选)'
  };

  function render() {
    ensureBar();
    var html = '<h4>采集选取 <span style="font-weight:400;color:#9aa4b2;">点选模式</span></h4>';
    html += '<div class="__ppx_btns">';
    ['container', 'field', 'pagination', 'detailField'].forEach(function (m) {
      html += '<button data-mode="' + m + '" class="' + (state.mode === m ? '__ppx_on' : '') + '">' + MODE_LABELS[m] + '</button>';
    });
    html += '<button class="__ppx_done" data-act="done">✔ 完成选取</button>';
    html += '</div>';

    // 容器
    html += '<div class="__ppx_sec"><b>列表块：</b>' + (state.container ? '<span class="__ppx_s">' + escapeHtml(state.container) + '</span>' : '<span class="__ppx_tip">未选（整页当 1 条）</span>') + '</div>';

    // 字段
    html += '<div class="__ppx_sec"><b>字段(' + state.fields.length + ')</b>';
    state.fields.forEach(function (f) {
      html += '<div class="__ppx_item"><b>' + escapeHtml(f.name) + '</b><span class="__ppx_s">' + escapeHtml(f.sample || f.selector) + (f.attr ? ' @' + f.attr : '') + '</span><span class="__ppx_del" data-del="field" data-id="' + f.id + '">×</span></div>';
    });
    html += '</div>';

    // 翻页
    if (state.pagination) {
      html += '<div class="__ppx_sec"><b>翻页：</b><span class="__ppx_s">' + escapeHtml(state.pagination) + '</span></div>';
    }

    // 详情
    html += '<div class="__ppx_sec"><b>详情字段(' + state.detailFields.length + ')</b>';
    if (state.detailLinkField) {
      html += '<div class="__ppx_tip">入口字段：' + escapeHtml(state.detailLinkField) + '</div>';
    }
    state.detailFields.forEach(function (f) {
      html += '<div class="__ppx_item"><b>' + escapeHtml(f.name) + '</b><span class="__ppx_s">' + escapeHtml(f.sample || f.selector) + (f.attr ? ' @' + f.attr : '') + '</span><span class="__ppx_del" data-del="detail" data-id="' + f.id + '">×</span></div>';
    });
    html += '</div>';

    html += '<div class="__ppx_tip">提示：先选「列表块」，再选「字段」。在字段模式点击链接会自动记录为详情入口。</div>';
    bar.innerHTML = html;
  }
  window.__ppxRenderToolbar = render;

  function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  // ----- 工具条点击处理 -----
  bar.addEventListener('click', function (ev) {
    var t = ev.target;
    ev.stopPropagation();
    if (t.dataset && t.dataset.mode) {
      state.mode = t.dataset.mode;
      render();
      return;
    }
    if (t.dataset && t.dataset.act === 'done') {
      emit({ type: 'done' });
      var tip = document.createElement('div');
      tip.style.cssText = 'position:fixed;top:0;left:0;right:0;background:#2e7d32;color:#fff;text-align:center;padding:8px;z-index:2147483647;font-size:14px;';
      tip.textContent = '已记录选择，请勿关闭此窗口；回到 PPX 点「开始采集」即可在本页采集';
      document.documentElement.appendChild(tip);
      setTimeout(function () { try { tip.remove(); } catch (e) {} }, 4000);
      return;
    }
    if (t.dataset && t.dataset.del) {
      var id = parseInt(t.dataset.id, 10);
      if (t.dataset.del === 'field') {
        state.fields = state.fields.filter(function (f) { return f.id !== id; });
      } else {
        state.detailFields = state.detailFields.filter(function (f) { return f.id !== id; });
      }
      emit({ type: 'sync', state: snapshot() });
      render();
      return;
    }
  }, true);

  function snapshot() {
    return {
      container: state.container,
      containerCount: state.containerCount,
      fields: state.fields,
      pagination: state.pagination,
      detailFields: state.detailFields,
      detailLinkField: state.detailLinkField
    };
  }

  // ----- 悬停高亮 -----
  var lastHover = null;
  document.addEventListener('mouseover', function (ev) {
    var t = ev.target;
    if (!t || t.closest && t.closest('#__ppx_bar')) return;
    if (lastHover && lastHover !== t) lastHover.classList.remove('__ppx_hover');
    lastHover = t;
    t.classList.add('__ppx_hover');
  }, true);
  document.addEventListener('mouseout', function (ev) {
    var t = ev.target;
    if (t && t.classList) t.classList.remove('__ppx_hover');
  }, true);

  // ----- 点击拾取 -----
  document.addEventListener('click', function (ev) {
    var t = ev.target;
    if (!t) return;
    if (t.closest && t.closest('#__ppx_bar')) return; // 工具条自身不拦截
    ev.preventDefault();
    ev.stopPropagation();
    ev.stopImmediatePropagation();

    if (state.mode === 'container') {
      var block = findRepeatingBlock(t);
      var built = buildContainerSelector(block);
      state.container = built.selector;
      var n = highlightMatches(built.selector);
      state.containerCount = n;
      emit({ type: 'container', selector: built.selector, sample: sampleOf(block, ''), count: n });
      render();
    } else if (state.mode === 'field') {
      var attr = autoAttr(t);
      var containerEl = state.container ? (function () {
        try { return t.closest(state.container); } catch (e) { return null; }
      })() : null;
      var sel = containerEl ? relativePath(t, containerEl) : cssPath(t, null);
      // 在字段模式点击链接 → 记录详情入口字段名
      var name = 'field' + (state.fields.length + 1);
      var fid = ++seq;
      var item = { id: fid, name: name, selector: sel, attr: attr, sample: sampleOf(t, attr) };
      state.fields.push(item);
      if (t.tagName.toLowerCase() === 'a' && !state.detailLinkField) {
        state.detailLinkField = name;
      }
      emit({ type: 'field', id: fid, name: name, selector: sel, attr: attr, sample: item.sample, isLink: t.tagName.toLowerCase() === 'a' });
      render();
    } else if (state.mode === 'pagination') {
      var psel = cssPath(t, null);
      state.pagination = psel;
      emit({ type: 'pagination', selector: psel, sample: sampleOf(t, '') });
      render();
    } else if (state.mode === 'detailField') {
      var dattr = autoAttr(t);
      var dsel = cssPath(t, null);
      var dname = 'detail' + (state.detailFields.length + 1);
      var did = ++seq;
      var ditem = { id: did, name: dname, selector: dsel, attr: dattr, sample: sampleOf(t, dattr) };
      state.detailFields.push(ditem);
      emit({ type: 'detailField', id: did, name: dname, selector: dsel, attr: dattr, sample: ditem.sample });
      render();
    }
  }, true);

  render();
  } // end install()

  boot();
})();
"""


# 浏览器反自动化检测（best-effort）：降低被 Cloudflare 等基础人机校验拦截的概率。
# 注意：对开启了「Managed Challenge / 强校验」的站点（如 linux.do）不保证有效，
# 那类站点通常还需配合真实指纹/住宅代理等更重的手段。
_WA_LAUNCH_ARGS = [
    '--disable-blink-features=AutomationControlled',
    '--disable-features=AutomationControlled',
]
# 统一一个真实的桌面 Chrome UA（Playwright 1.48 内核为 Chromium 130），
# 同时避免无头模式 UA 里出现 HeadlessChrome 这一明显特征。
_WA_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'
)
# 注入到页面最前面的反检测脚本（抹掉常见自动化特征）。
_STEALTH_INIT = r"""
(() => {
  try { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); } catch (e) {}
  try { window.chrome = window.chrome || { runtime: {} }; } catch (e) {}
  try { Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh', 'en'] }); } catch (e) {}
  try { Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] }); } catch (e) {}
  try {
    var q = navigator.permissions && navigator.permissions.query;
    if (q) {
      navigator.permissions.query = function (p) {
        return (p && p.name === 'notifications')
          ? Promise.resolve({ state: Notification.permission })
          : q(p);
      };
    }
  } catch (e) {}
})();
"""


class WebAutoTool:
    """网页自动化采集工具"""

    # 共享状态延迟初始化（避免与多重继承的 __init__ 冲突）
    _wa_lock: Optional[threading.Lock] = None
    _wa_init_guard = threading.Lock()

    # ------------------------------------------------------------------ #
    # 浏览器内核下载源（国内 / 海外多地址，避免单一地址下载失败）
    # host 为空表示使用 playwright 内置默认 CDN；非空时通过
    # PLAYWRIGHT_DOWNLOAD_HOST 覆盖，下载路径仍为 builds/chromium/<rev>/...
    # ------------------------------------------------------------------ #
    _WA_DOWNLOAD_SOURCES: List[Dict[str, str]] = [
        {
            'id': 'npmmirror',
            'name': '国内镜像 · npmmirror（淘宝，推荐国内用户）',
            'host': 'https://cdn.npmmirror.com/binaries/playwright',
            'region': 'cn',
        },
        {
            'id': 'default',
            'name': '官方默认（海外节点，自动选择）',
            'host': '',
            'region': 'global',
        },
        {
            'id': 'azure',
            'name': '海外官方 · Azure CDN',
            'host': 'https://playwright.azureedge.net',
            'region': 'global',
        },
        {
            'id': 'akamai',
            'name': '海外官方 · Akamai 节点',
            'host': 'https://playwright-akamai.azureedge.net',
            'region': 'global',
        },
        {
            'id': 'verizon',
            'name': '海外官方 · Verizon 节点',
            'host': 'https://playwright-verizon.azureedge.net',
            'region': 'global',
        },
    ]

    # ------------------------------------------------------------------ #
    # 内部：共享状态初始化与访问
    # ------------------------------------------------------------------ #
    def _wa_ensure(self) -> None:
        """惰性初始化共享状态（线程锁、状态字典）。"""
        if self._wa_lock is None:
            with self._wa_init_guard:
                if self._wa_lock is None:
                    self._wa_initialize()
                    self._wa_lock = threading.Lock()

    def _wa_initialize(self):
        # 点选会话状态
        self._wa_pick: Dict[str, Any] = self._wa_blank_pick()
        self._wa_pick_thread: Optional[threading.Thread] = None
        self._wa_pick_stop = threading.Event()
        # 采集任务状态
        self._wa_run: Dict[str, Any] = self._wa_blank_run()
        self._wa_driver = None
        self._wa_run_stop = threading.Event()
        self._wa_active_cancel = None
        self._wa_waiter = None
        # 浏览器对象始终由点选会话线程持有，处理完请求后释放。
        self._wa_collect_req: Optional[Dict[str, Any]] = None
        # 浏览器内核下载状态
        self._wa_install: Dict[str, Any] = {
            'installing': False, 'done': False, 'success': False,
            'progress': -1, 'error': '', 'host': '',
        }
        self._wa_install_thread: Optional[threading.Thread] = None

    @staticmethod
    def _wa_blank_pick() -> Dict[str, Any]:
        return {
            'active': False, 'url': '', 'mode': 'container',
            'container': '', 'containerSample': '', 'containerCount': 0,
            'fields': [], 'pagination': '',
            'detailActive': False, 'detailFields': [], 'detailLinkField': '',
            'done': False, 'error': '',
        }

    @staticmethod
    def _wa_blank_run() -> Dict[str, Any]:
        return {
            'running': False, 'stopping': False, 'done': False, 'success': False,
            'page': 0, 'total': 0, 'columns': [], 'rows': [],
            'outputPath': '', 'error': '',
        }

    # ------------------------------------------------------------------ #
    # 内部：playwright 可用性 / 内核检测
    # ------------------------------------------------------------------ #
    @staticmethod
    def _wa_playwright_ready() -> bool:
        """playwright python 包是否可导入。"""
        try:
            import importlib.util
            return importlib.util.find_spec('playwright') is not None
        except Exception:
            return False

    @staticmethod
    def _wa_browsers_dir() -> Path:
        """Return one writable, absolute cache path for detection, install and launch."""
        env = os.path.expandvars(os.path.expanduser(
            os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '').strip()
        ))
        # "0" is Playwright's special package-local mode. In a frozen app that
        # resolves inside _internal/playwright and may be unwritable; empty and
        # relative values are also not stable across launch working directories.
        if env and env != '0':
            custom = Path(env)
            if custom.is_absolute():
                return custom.resolve()
        if sys.platform.startswith('win'):
            base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
            default = Path(base) / 'ms-playwright'
        elif sys.platform == 'darwin':
            default = Path.home() / 'Library' / 'Caches' / 'ms-playwright'
        else:
            default = Path.home() / '.cache' / 'ms-playwright'
        return default.resolve()

    @staticmethod
    def _wa_expected_chromium_dirs() -> List[str]:
        """读取当前 playwright 包要求的 chromium 内核目录名（含修订号）。

        从 playwright 自带的 browsers.json 解析期望修订号，确保检测到的内核
        与已安装的 playwright 版本严格匹配；否则残留的旧/新修订号内核会被误判
        为「已就绪」，导致实际 launch 时报「请运行 playwright install」版本不符。
        返回空列表表示无法确定（调用方回退到宽松匹配）。
        """
        try:
            import importlib.util
            spec = importlib.util.find_spec('playwright')
            if not spec or not spec.origin:
                return []
            json_path = Path(spec.origin).parent / 'driver' / 'package' / 'browsers.json'
            data = json.loads(json_path.read_text(encoding='utf-8'))
        except Exception:
            return []
        dirs: List[str] = []
        for browser in data.get('browsers', []):
            name = browser.get('name', '')
            revision = browser.get('revision')
            # 仅关注启动所需的 chromium 主内核（排除 headless/tip-of-tree 项）
            if (not revision or not name.startswith('chromium')
                    or name != 'chromium'
                    or not browser.get('installByDefault', False)):
                continue
            dirs.append(f"{name.replace('-', '_')}-{revision}")
        return dirs

    @staticmethod
    def _wa_chromium_executable_candidates(directory: Path) -> List[Path]:
        """Known Chromium executable layouts used by supported Playwright revisions."""
        if sys.platform.startswith('win'):
            return [directory / relative for relative in (
                'chrome-win/chrome.exe', 'chrome-win64/chrome.exe', 'chrome.exe',
            )]
        if sys.platform == 'darwin':
            return [directory / relative for relative in (
                'chrome-mac/Chromium.app/Contents/MacOS/Chromium',
                'chrome-mac-x64/Chromium.app/Contents/MacOS/Chromium',
                'chrome-mac-arm64/Chromium.app/Contents/MacOS/Chromium',
                'Chromium.app/Contents/MacOS/Chromium',
            )]
        return [directory / relative for relative in (
            'chrome-linux/chrome', 'chrome-linux64/chrome', 'chrome',
        )]

    @classmethod
    def _wa_chromium_directory_ready(cls, directory: Path) -> bool:
        return any(candidate.is_file() for candidate in cls._wa_chromium_executable_candidates(directory))

    @classmethod
    def _wa_chromium_executable_path(cls) -> Optional[Path]:
        """Resolve the executable matching the installed Playwright revision."""
        base = cls._wa_browsers_dir()
        expected = cls._wa_expected_chromium_dirs()
        directories = [base / dirname for dirname in expected]
        if not expected:
            directories = [Path(value) for value in glob.glob(str(base / 'chromium-*'))]
        for directory in directories:
            for candidate in cls._wa_chromium_executable_candidates(directory):
                if candidate.is_file():
                    return candidate.resolve()
        return None

    @classmethod
    def _wa_chromium_installed(cls) -> bool:
        """检测与当前 playwright 版本匹配的 chromium 内核是否已下载。"""
        return cls._wa_chromium_executable_path() is not None

    def _wa_pick_launch_options(self) -> Dict[str, Any]:
        """Build launch kwargs from the same executable checked by status/install."""
        executable_path = self._wa_chromium_executable_path()
        if executable_path is None:
            raise RuntimeError('未找到与当前 Playwright 版本匹配的 Chromium 可执行文件')
        return {
            'headless': False,
            'executable_path': str(executable_path),
            'args': _WA_LAUNCH_ARGS,
            'locale': 'zh-CN',
            'user_agent': _WA_USER_AGENT,
        }

    # ------------------------------------------------------------------ #
    # 1. 状态查询
    # ------------------------------------------------------------------ #
    def webauto_status(self):
        """返回 playwright/内核就绪状态及当前是否有点选/采集进行中。"""
        try:
            self._wa_ensure()
            ready = self._wa_playwright_ready()
            installed = self._wa_chromium_installed() if ready else False
            with self._wa_lock:
                picking = bool(self._wa_pick.get('active'))
                running = bool(self._wa_run.get('running'))
            return api_success(
                installed=installed, ready=ready,
                picking=picking, running=running,
            )
        except Exception as exc:
            return api_error(f'获取状态失败：{exc}')

    # ------------------------------------------------------------------ #
    # 2. 浏览器内核下载源 / 安装
    # ------------------------------------------------------------------ #
    def webauto_download_sources(self):
        """返回可选的浏览器内核下载源（国内 / 海外多地址）。

        前端据此渲染「下载来源」下拉，并把所选 source / host 回传给
        webauto_install_browser，避免单一地址下载失败。
        """
        try:
            return api_success(sources=[dict(s) for s in self._WA_DOWNLOAD_SOURCES])
        except Exception as exc:
            return api_error(f'获取下载源失败：{exc}')

    @classmethod
    def _wa_resolve_source_host(cls, source_id: str) -> str:
        """按预设下载源 id 解析对应的 host。"""
        for s in cls._WA_DOWNLOAD_SOURCES:
            if s['id'] == source_id:
                return s['host']
        return ''

    @classmethod
    def _wa_resolve_download_host(cls, options: Dict | None) -> str:
        """从前端 options 解析最终下载地址（PLAYWRIGHT_DOWNLOAD_HOST）。

        优先级：显式 host > 预设 source id。空字符串表示用官方默认 CDN。
        """
        options = options or {}
        host = str(options.get('host') or '').strip()
        if not host:
            src_id = str(options.get('source') or '').strip()
            if src_id and src_id != 'custom':
                host = cls._wa_resolve_source_host(src_id)
        host = host.strip().rstrip('/')
        if host and not re.match(r'^https?://', host, re.I):
            host = 'https://' + host
        return host

    def webauto_install_browser(self, options: Dict | None = None):
        """启动后台线程下载 chromium 内核。

        options 可选：
          - host:   直接指定下载地址（优先级最高，支持自定义镜像）
          - source: 预设下载源 id（见 webauto_download_sources）
        """
        try:
            self._wa_ensure()
            if not self._wa_playwright_ready():
                return api_error('未检测到 playwright 依赖，请先运行 pnpm run init 安装环境')
            if self._wa_chromium_installed():
                return api_success('浏览器内核已就绪', installed=True)
            host = self._wa_resolve_download_host(options)
            with self._wa_lock:
                if self._wa_install['installing']:
                    return api_success('已开始下载浏览器内核')
                self._wa_install = {
                    'installing': True, 'done': False, 'success': False,
                    'progress': 0, 'error': '', 'host': host,
                }
            self._wa_install_thread = threading.Thread(
                target=self._wa_install_worker, args=(host,), daemon=True,
            )
            self._wa_install_thread.start()
            return api_success('已开始下载浏览器内核')
        except Exception as exc:
            return api_error(f'启动下载失败：{exc}')

    def _wa_install_worker(self, host: str = '') -> None:
        """后台线程：执行 playwright install chromium，实时解析进度。

        host 非空时通过 PLAYWRIGHT_DOWNLOAD_HOST 指定下载源（国内 / 海外镜像）。
        """
        try:
            command = _wa_install_command()
            env = _wa_install_environment(host)
            output_tail = ''
            # Use Node + Playwright's bundled CLI in both source and frozen applications.
            # sys.executable points at the app EXE after freezing and cannot handle `-m`.
            proc = subprocess.Popen(
                command,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace',
                env=env, **_wa_install_creation_options(),
            )
            pct_re = re.compile(r'(\d{1,3})\s*%')
            for line in iter(proc.stdout.readline, ''):
                if not line:
                    break
                output_tail = (output_tail + line)[-8000:]
                low = line.lower()
                progress = -1
                match = pct_re.search(line)
                if match:
                    try:
                        progress = max(0, min(100, int(match.group(1))))
                    except Exception:
                        progress = -1
                elif 'download' in low:
                    progress = 10
                elif 'extract' in low or 'unzip' in low:
                    progress = 80
                with self._wa_lock:
                    if progress >= 0:
                        self._wa_install['progress'] = progress
            proc.wait()
            installed = self._wa_chromium_installed()
            success = proc.returncode == 0 and installed
            with self._wa_lock:
                self._wa_install['installing'] = False
                self._wa_install['done'] = True
                self._wa_install['success'] = success
                self._wa_install['progress'] = 100 if success else self._wa_install['progress']
                if not success:
                    details = _wa_sanitize_install_diagnostic(output_tail)
                    reason = f'Playwright 安装命令退出码 {proc.returncode}'
                    if proc.returncode == 0 and not installed:
                        reason = '安装命令已结束，但未找到完整的 Chromium 可执行文件'
                    self._wa_install['error'] = f'{reason}。可切换下载来源后重试。{details}'
        except Exception as exc:
            with self._wa_lock:
                self._wa_install['installing'] = False
                self._wa_install['done'] = True
                self._wa_install['success'] = False
                self._wa_install['error'] = f'下载异常：{_wa_sanitize_install_diagnostic(str(exc))}'

    # ------------------------------------------------------------------ #
    # 3. 安装进度
    # ------------------------------------------------------------------ #
    def webauto_install_status(self):
        """轮询内核下载进度。"""
        try:
            self._wa_ensure()
            with self._wa_lock:
                st = dict(self._wa_install)
            return api_success(
                installing=bool(st['installing']),
                done=bool(st['done']),
                success=bool(st['success']),
                progress=int(st['progress']),
                error=st['error'],
            )
        except Exception as exc:
            return api_error(f'获取下载进度失败：{exc}')

    # ------------------------------------------------------------------ #
    # 4. 启动点选
    # ------------------------------------------------------------------ #
    def webauto_pick_start(self, options: Dict | None = None):
        """启动可视化点选会话（后台线程开有头浏览器并注入点选脚本）。"""
        try:
            self._wa_ensure()
            options = options or {}
            url = str(options.get('url') or '').strip()
            if not url:
                return api_error('请输入要采集的网页地址')
            if not re.match(r'^https?://', url, re.I):
                url = 'http://' + url
            if not self._wa_playwright_ready():
                return api_error('未检测到 playwright 依赖，请先运行 pnpm run init 安装环境')
            if not self._wa_chromium_installed():
                return api_error('浏览器内核尚未安装，请先点击「下载浏览器内核」')
            with self._wa_lock:
                owner = self._wa_pick_thread
                if owner is not None and owner.is_alive():
                    if self._wa_pick_stop.is_set():
                        return api_error('前一个点选窗口仍在关闭，请稍后重试', closing=True)
                    return api_error('已有一个点选会话在进行中，请先关闭')
                if self._wa_run.get('running') or self._wa_waiter is not None:
                    return api_error('正在采集中，无法同时点选')
                self._wa_pick = {**self._wa_blank_pick(), 'active': True, 'url': url}
                self._wa_pick_stop = threading.Event()
                self._wa_pick_thread = threading.Thread(target=self._wa_pick_worker, args=(url,), daemon=True)
                try:
                    self._wa_pick_thread.start()
                except Exception:
                    self._wa_pick['active'] = False
                    self._wa_pick_thread = None
                    raise
            return api_success('点选已启动')
        except Exception as exc:
            return api_error(f'启动点选失败：{exc}')

    def _wa_pick_worker(self, url: str) -> None:
        """后台线程：完整的点选会话生命周期（线程亲和的 playwright 全在此线程内）。"""
        playwright = browser = page = None
        try:
            from playwright.sync_api import sync_playwright

            def on_event(source, payload):
                """页面 JS 通过 window.__ppxEvent 回调进入这里（带锁更新状态）。"""
                try:
                    self._wa_handle_pick_event(payload)
                except Exception:
                    pass
                return True

            if self._wa_pick_stop.is_set():
                return
            playwright = sync_playwright().start()
            # This driver is owned exclusively by this collection session.
            self._wa_driver = playwright._impl_obj._connection._transport._proc
            profile = Path(Config.appDataDir) / 'webauto' / 'browser-profile'
            profile.mkdir(parents=True, exist_ok=True)
            browser = context = playwright.chromium.launch_persistent_context(
                str(profile), **self._wa_pick_launch_options(),
            )
            if self._wa_pick_stop.is_set():
                return
            context.set_default_timeout(5000)
            context.set_default_navigation_timeout(15000)
            context.add_init_script(_STEALTH_INIT)
            page = context.new_page()

            # 诊断：把浏览器控制台 [PPXBAR] 日志与页面 JS 错误转发到后端终端，
            # 便于排查工具条不显示的问题（只透传我们自己的日志与 error，避免刷屏）。
            def _on_console(msg):
                try:
                    text = msg.text
                    mtype = msg.type
                except Exception:
                    text, mtype = str(msg), ''
                if 'PPXBAR' in text or mtype == 'error':
                    print(f'[webauto:console:{mtype}] {text}', flush=True)

            page.on('console', _on_console)
            page.on('pageerror', lambda err: print(f'[webauto:pageerror] {err}', flush=True))

            # 暴露回调 + 注入脚本（init_script 保证后续导航也注入）
            page.expose_binding('__ppxEvent', on_event)
            page.add_init_script(_PICK_SCRIPT)

            def reinject(_frame=None):
                try:
                    page.evaluate(_PICK_SCRIPT)
                except Exception as exc:
                    print(f'[webauto:reinject-error] {exc}', flush=True)

            page.on('framenavigated', reinject)

            try:
                if self._wa_pick_stop.is_set():
                    return
                page.goto(url, wait_until='domcontentloaded', timeout=60000)
            except Exception:
                # 加载超时也继续，让用户能在已渲染的部分上点选
                pass
            reinject()

            # 主循环：在【同一浏览器/同一会话】里待命，处理采集请求，直到用户关闭会话或手动关窗。
            # 注意：点选「完成」(done) 不再关闭浏览器——保持打开以便在已通过 CF/登录的会话内直接采集。
            while not self._wa_pick_stop.is_set():
                # 1) 取采集请求并就地执行（线程亲和：采集与点选共用同一线程/页面）
                req = None
                with self._wa_lock:
                    if self._wa_collect_req is not None:
                        req = self._wa_collect_req
                        self._wa_collect_req = None
                if req is not None:
                    self._wa_collect_in_session(page, context, req)
                    continue
                # 2) 同步 Playwright 必须由 owner 线程 pump 消息；等待时也处理
                # expose_binding 回调，否则 JS 状态变化但服务端点选状态一直为空。
                try:
                    page.wait_for_timeout(200)
                except Exception:
                    # 用户正常关闭窗口，或明确取消时，Playwright 会在 wait 处抛异常。
                    # 这些属于正常结束；其他 driver/page 故障继续交给外层记录。
                    if self._wa_pick_stop.is_set() or page.is_closed():
                        break
                    raise
                if page.is_closed():
                    break
        except Exception as exc:
            with self._wa_lock:
                self._wa_pick['error'] = _wa_format_pick_error(exc)
                self._wa_pick['done'] = True
        finally:
            # 在本线程内关闭，保证线程亲和
            try:
                if browser is not None:
                    browser.close()
            except Exception:
                pass
            try:
                if playwright is not None:
                    playwright.stop()
            except Exception:
                pass
            with self._wa_lock:
                if self._wa_pick_stop.is_set():
                    self._wa_pick = self._wa_blank_pick()
                self._wa_pick['active'] = False
                self._wa_driver = None
                self._wa_collect_req = None
                if self._wa_run.get('running'):
                    self._wa_run.update(running=False, stopping=False, done=True, success=False, error='浏览器会话已关闭，请重新打开后重试')

    def _wa_handle_pick_event(self, payload: Dict[str, Any]) -> None:
        """处理来自页面的点选事件，更新加锁的共享状态。"""
        if not isinstance(payload, dict):
            return
        etype = payload.get('type')
        with self._wa_lock:
            if etype == 'container':
                self._wa_pick['container'] = payload.get('selector', '')
                self._wa_pick['containerSample'] = payload.get('sample', '')
                self._wa_pick['containerCount'] = max(0, int(payload.get('count') or 0))
                self._wa_pick['mode'] = 'container'
            elif etype == 'field':
                self._wa_pick['fields'].append({
                    'id': str(payload.get('id', '')),
                    'name': payload.get('name', ''),
                    'selector': payload.get('selector', ''),
                    'attr': payload.get('attr', ''),
                    'sample': payload.get('sample', ''),
                })
                # 记录详情入口字段（首次点击链接进入详情）
                if payload.get('isLink') and not self._wa_pick['detailLinkField']:
                    self._wa_pick['detailLinkField'] = payload.get('name', '')
                self._wa_pick['mode'] = 'field'
            elif etype == 'pagination':
                self._wa_pick['pagination'] = payload.get('selector', '')
                self._wa_pick['mode'] = 'pagination'
            elif etype == 'detailField':
                self._wa_pick['detailActive'] = True
                self._wa_pick['detailFields'].append({
                    'id': str(payload.get('id', '')),
                    'name': payload.get('name', ''),
                    'selector': payload.get('selector', ''),
                    'attr': payload.get('attr', ''),
                    'sample': payload.get('sample', ''),
                })
                self._wa_pick['mode'] = 'detailField'
            elif etype == 'done':
                self._wa_pick['done'] = True
            elif etype == 'sync':
                # 页面侧删除项后整体同步
                st = payload.get('state') or {}
                if 'container' in st:
                    self._wa_pick['container'] = st.get('container', '')
                if 'containerCount' in st:
                    self._wa_pick['containerCount'] = max(0, int(st.get('containerCount') or 0))
                if 'pagination' in st:
                    self._wa_pick['pagination'] = st.get('pagination', '')
                if 'detailLinkField' in st:
                    self._wa_pick['detailLinkField'] = st.get('detailLinkField', '')
                if isinstance(st.get('fields'), list):
                    self._wa_pick['fields'] = [{
                        'id': str(f.get('id', '')),
                        'name': f.get('name', ''),
                        'selector': f.get('selector', ''),
                        'attr': f.get('attr', ''),
                        'sample': f.get('sample', ''),
                    } for f in st['fields']]
                if isinstance(st.get('detailFields'), list):
                    self._wa_pick['detailFields'] = [{
                        'id': str(f.get('id', '')),
                        'name': f.get('name', ''),
                        'selector': f.get('selector', ''),
                        'attr': f.get('attr', ''),
                        'sample': f.get('sample', ''),
                    } for f in st['detailFields']]

    # ------------------------------------------------------------------ #
    # 5. 点选状态（前端高频轮询）
    # ------------------------------------------------------------------ #
    def webauto_pick_state(self):
        """返回当前点选会话的实时状态。"""
        try:
            self._wa_ensure()
            with self._wa_lock:
                st = self._wa_pick
                return api_success(
                    active=bool(st['active']),
                    closing=bool(self._wa_pick_stop.is_set() and self._wa_pick_thread and self._wa_pick_thread.is_alive()),
                    url=st['url'],
                    mode=st['mode'],
                    container=st['container'],
                    containerSample=st['containerSample'],
                    containerCount=st['containerCount'],
                    fields=[dict(f) for f in st['fields']],
                    pagination=st['pagination'],
                    detailActive=bool(st['detailActive']),
                    detailFields=[dict(f) for f in st['detailFields']],
                    done=bool(st['done']),
                    error=st['error'],
                )
        except Exception as exc:
            return api_error(f'获取点选状态失败：{exc}')

    # ------------------------------------------------------------------ #
    # 6. 关闭会话（取消点选 / 结束整个任务，关闭浏览器）
    # ------------------------------------------------------------------ #
    def webauto_pick_cancel(self):
        """关闭浏览器会话、停止采集、清空状态。"""
        try:
            self._wa_ensure()
            with self._wa_lock:
                owner = self._wa_pick_thread
                self._wa_pick_stop.set()
                if self._wa_run.get('running'):
                    self._wa_request_stop_locked()
            # Navigation can still be waiting. The worker alone releases the
            # profile, so never advertise it as available until it has exited.
            if owner is not None:
                owner.join(timeout=0.3)
            with self._wa_lock:
                if owner is self._wa_pick_thread:
                    if owner and owner.is_alive():
                        return api_success('正在关闭点选浏览器', closing=True)
                    self._wa_pick = self._wa_blank_pick()
                    self._wa_collect_req = None
            return api_success('已关闭浏览器', closing=False)
        except Exception as exc:
            return api_error(f'关闭失败：{exc}')

    # webauto_session_close 是 webauto_pick_cancel 的语义别名（结束整个任务）
    def webauto_session_close(self):
        """结束整个采集任务并关闭浏览器（与取消点选同义）。"""
        return self.webauto_pick_cancel()

    # ------------------------------------------------------------------ #
    # 7. 完成点选（不关闭浏览器：保持会话以便在同一浏览器内采集）
    # ------------------------------------------------------------------ #
    def webauto_pick_finish(self):
        """标记点选阶段完成并返回当前配置快照；浏览器保持打开以便就地采集。"""
        try:
            self._wa_ensure()
            with self._wa_lock:
                st = self._wa_pick
                if not st['active'] or self._wa_pick_stop.is_set():
                    return api_error('当前点选窗口已关闭或正在关闭，请重新打开')
                st['done'] = True
                config = {
                    'url': st['url'],
                    'container': st['container'],
                    'fields': [
                        {'id': f['id'], 'name': f['name'], 'selector': f['selector'], 'attr': f['attr']}
                        for f in st['fields']
                    ],
                    'pagination': st['pagination'],
                    'detailEnabled': bool(st['detailFields']),
                    'detailLinkField': st['detailLinkField'],
                    'detailFields': [
                        {'id': f['id'], 'name': f['name'], 'selector': f['selector'], 'attr': f['attr']}
                        for f in st['detailFields']
                    ],
                }
            return api_success('已完成选取', config=config)
        except Exception as exc:
            return api_error(f'完成选取失败：{exc}')

    # ------------------------------------------------------------------ #
    # 8. 启动采集（在点选用的同一浏览器/同一会话内执行，复用已通过 CF/登录的页面）
    # ------------------------------------------------------------------ #
    def webauto_collect(self, options=None):
        """Task queue adapter; the browser stays on its owning session thread."""
        self._wa_ensure()
        # Keep a sample from resetting the shared status in the short interval
        # between the session finishing and the queue reading the final result.
        with self._wa_lock:
            if self._wa_waiter is not None:
                return api_error('已有采集任务在进行中，请等待处理结束')
            self._wa_waiter = threading.get_ident()
        try:
            return self._wa_wait_collection(options)
        finally:
            with self._wa_lock:
                self._wa_waiter = None

    def _wa_wait_collection(self, options):
        context = current_context()
        if context and context.cancel.is_set():
            return api_error('采集已取消')
        started = self.webauto_collect_start(options)
        if started.get('code') != 0:
            return started
        cancel_started = None
        while True:
            if context and context.cancel.is_set():
                with self._wa_lock:
                    if not self._wa_run['running'] or self._wa_active_cancel is not context.cancel:
                        driver_process = None
                    else:
                        self._wa_request_stop_locked()
                        driver_process = getattr(self, '_wa_driver', None) if self._wa_run['running'] else None
                cancel_started = cancel_started or time.monotonic()
                if (time.monotonic() - cancel_started > 2 and driver_process is not None
                        and getattr(driver_process, 'returncode', None) is None):
                    import psutil
                    try:
                        driver = psutil.Process(driver_process.pid)
                        if driver.ppid() == os.getpid():
                            owned = driver.children(recursive=True) + [driver]
                            for process in reversed(owned):
                                try:
                                    process.terminate()
                                except psutil.Error:
                                    pass
                            _, remaining = psutil.wait_procs(owned, timeout=1)
                            for process in remaining:
                                try:
                                    process.kill()
                                except psutil.Error:
                                    pass
                    except psutil.Error:
                        pass
                    with self._wa_lock:
                        if self._wa_driver is driver_process:
                            self._wa_driver = None
                            self._wa_pick_stop.set()
            state = self.webauto_run_status()
            if state.get('code') != 0:
                return state
            if context:
                limit = int(((options or {}).get('pagination') or {}).get('maxPages') or 1)
                context.emit(progress=None, current=state.get('page', 0), total=limit,
                             message=f'第 {state.get("page", 0)} 页，已采集 {state.get("total", 0)} 条')
            if state.get('done'):
                with self._wa_lock:
                    if context and self._wa_active_cancel is context.cancel:
                        self._wa_active_cancel = None
                if state.get('outputPath'):
                    publish_output(state['outputPath'])
                # Samples have no durable result. A failed sample or a page of
                # blank rows must never count as a completed partial collection.
                partial = bool(not (options or {}).get('sampleOnly') and not state.get('success')
                               and state.get('total') and (state.get('resultId') or state.get('outputPath')))
                return {**state, 'code': 0 if state.get('success') or partial else -1, 'partial': partial,
                        'msg': state.get('error') or f'采集完成，共 {state.get("total", 0)} 条',
                        'errorCode': 'COLLECTION_FAILED' if not state.get('success') else None}
            time.sleep(0.15)

    def webauto_collect_preview(self, options=None):
        return self.webauto_collect({**(options or {}), 'retryResultId': '', 'pagination': {'enabled': False, 'maxPages': 1},
                                     'limit': 10, 'export': {}, 'sampleOnly': True})

    @staticmethod
    def _wa_result_revision(result):
        return str(result.get('updatedAt') or 0) + '-' + str(len(result.get('rows') or []))

    @classmethod
    def _wa_summary(cls, result):
        if not isinstance(result, dict) or not has_values(result.get('rows')):
            return None
        rows = result['rows']
        return {
            'id': str(result.get('id') or 'legacy'), 'updatedAt': result.get('updatedAt') or 0,
            'total': len(rows), 'columns': columns_for(rows, result.get('columns')),
            'partial': bool(result.get('partial')), 'revision': cls._wa_result_revision(result),
            'failureCount': len(result.get('detailFailures') or []),
        }

    def _wa_summaries(self):
        items = StateStore(Config.appDataDir).record_summaries(
            'webauto', 'collections', Path(Config.appDataDir) / 'webauto' / 'results.json',
            self._wa_summary, latest_key='result',
        )
        return sorted(items, key=lambda item: item['updatedAt'], reverse=True)

    def _wa_result(self, options):
        result_id = str(options.get('resultId') or '')
        if not result_id:
            items = self._wa_summaries()
            result_id = items[0]['id'] if items else ''
        result = StateStore(Config.appDataDir).record(
            'webauto', 'collections', result_id, latest_key='result',
            legacy_path=Path(Config.appDataDir) / 'webauto' / 'results.json',
        )
        if not result or not has_values(result.get('rows')):
            raise ValueError('找不到所选的采集结果，请刷新记录后重新选择')
        if options.get('revision') and options['revision'] != self._wa_result_revision(result):
            raise ValueError('采集结果已变化，请刷新预览后再导出')
        return result

    def webauto_results(self):
        """Saved collections are local. No browser session is required."""
        try:
            return api_success('已读取本机采集记录', items=self._wa_summaries())
        except Exception as exc:
            return api_error(f'读取本机采集记录失败：{exc}')

    def webauto_result_preview(self, options=None):
        try:
            options = options or {}
            if not options.get('resultId'):
                raise ValueError('请先选择采集记录')
            result = self._wa_result(options)
            offset = max(0, int(options.get('offset') or 0))
            limit = min(100, max(1, int(options.get('limit') or 30)))
            view = prepare_table(result, options.get('view'), window=(offset, offset + limit))
            return api_success('已生成导出预览', **view, revision=self._wa_result_revision(result))
        except Exception as exc:
            return api_error(f'预览失败：{exc}')

    def webauto_export(self, options=None):
        try:
            options = options or {}
            result = self._wa_result(options)
            view = prepare_table(result, options.get('view'))
            output = self._wa_export(view['rows'], view['columns'], {**options, 'format': options.get('format') or 'excel'})
            return api_success('采集结果已导出', outputPath=output, total=view['total'], sourceCount=view['sourceCount'],
                               resultId=result.get('id') or 'legacy')
        except Exception as exc:
            return api_error(f'导出失败：{exc}', errorCode='EXPORT_FAILED')

    def webauto_collect_start(self, options: Dict | None = None):
        """在当前点选会话的浏览器里就地采集。

        选择器（container / 各字段 / 翻页 / 详情字段）一律取自服务端点选状态，
        前端只需传可编辑项：字段名 / 类型、翻页与详情开关、条数上限、导出格式。
        """
        try:
            self._wa_ensure()
            options = options or {}
            retry_id = options.get('retryResultId')
            previous = self._wa_result({'resultId': retry_id}) if retry_id else None
            with self._wa_lock:
                if self._wa_pick_stop.is_set() or not self._wa_pick.get('active'):
                    return api_error('浏览器会话未打开，请先点击「打开浏览器开始点选」')
                if self._wa_run.get('running') or self._wa_waiter not in (None, threading.get_ident()):
                    return api_error('已有采集任务在进行中')
                if self._wa_collect_req is not None:
                    return api_error('采集正在排队启动，请稍候')
                if retry_id:
                    if not previous.get('config'):
                        return api_error('此记录缺少续采信息，请重新验证样本后采集')
                    config = {**previous['config'], '_resumeRows': previous['rows'], '_resume': previous.get('resume', {}),
                              '_retryDetails': previous.get('detailFailures', [])}
                else:
                    config = self._wa_build_collect_config(options)
                if not config['fields']:
                    return api_error('请先在浏览器里点选至少一个字段')
                if not options.get('retryResultId'):
                    selected_fields = config['fields'] + (config['detail']['fields'] if config['detail']['enabled'] else [])
                    names = [str(field.get('name') or '').strip().casefold() for field in selected_fields]
                    if not all(names) or len(names) != len(set(names)):
                        return api_error('请为每列填写不同的字段名，包含启用的详情字段')
                    detail = config['detail']
                    if (options.get('detail') or {}).get('enabled'):
                        if not detail['enabled'] or not any(
                                field['name'] == detail['linkField'] and field.get('attr') == 'href'
                                for field in config['fields']):
                            return api_error('详情入口或详情字段已经变化，请重新点选并验证样本')
                    if (options.get('pagination') or {}).get('enabled') and not config['pagination']['enabled']:
                        return api_error('下一页按钮已经变化，请重新点选并验证样本')
                    pagination = config['pagination']
                    if pagination['enabled'] and not (
                            1 <= pagination['maxPages'] <= 500 and 0 <= pagination['waitMs'] <= 20000):
                        return api_error('翻页范围为 1 至 500 页，翻页等待时间为 0 至 20000 毫秒')
                    if not 0 <= config['limit'] <= 100000:
                        return api_error('采集上限应为 0 至 100000 行，0 表示不限行数')
                task = current_context()
                if task and task.cancel.is_set():
                    return api_error('采集已取消')
                self._wa_active_cancel = task.cancel if task else None
                self._wa_run = self._wa_blank_run()
                self._wa_run['running'] = True
                self._wa_run['createdAt'] = time.time()
                self._wa_run['columns'] = self._wa_compute_columns(config)
                # 交给点选线程执行（线程亲和）
                self._wa_run_stop.clear()
                self._wa_collect_req = config
            return api_success('采集已开始')
        except Exception as exc:
            return api_error(f'启动采集失败：{exc}')

    def _wa_build_collect_config(self, options: Dict[str, Any]) -> Dict[str, Any]:
        """合并：服务端点选状态里的选择器 + 前端传入的可编辑项，组装采集配置。

        必须在持有 self._wa_lock 的上下文中调用（读取 self._wa_pick）。
        """
        st = self._wa_pick
        # 字段名/类型覆盖：按 id 对应（前端 options.fields=[{id,name,attr}]）
        name_by_id = {}
        attr_by_id = {}
        for f in (options.get('fields') or []):
            fid = str(f.get('id', ''))
            if fid:
                name_by_id[fid] = f.get('name', '')
                attr_by_id[fid] = f.get('attr', '')
        fields = []
        for f in st['fields']:
            fid = str(f.get('id', ''))
            if isinstance(options.get('fields'), list) and fid and fid not in name_by_id:
                continue
            fields.append({
                'name': str(name_by_id.get(fid, f.get('name')) or '').strip(),
                'selector': f.get('selector', ''),
                'attr': attr_by_id.get(fid, f.get('attr', '')),
            })
        pg_opt = options.get('pagination') or {}
        raw_detail_opt = options.get('detail') or {}
        detail_opt = raw_detail_opt if isinstance(raw_detail_opt, dict) else {}
        # 详情字段和普通字段一样：只接受按 id 修改的名称/属性，选择器始终以
        # 服务端点选状态为准，避免前端传入的任意选择器影响当前浏览器会话。
        detail_name_by_id = {}
        detail_attr_by_id = {}
        detail_options = detail_opt.get('fields') if isinstance(detail_opt, dict) else []
        if isinstance(detail_options, list):
            for f in detail_options:
                if not isinstance(f, dict):
                    continue
                fid = str(f.get('id', ''))
                if fid:
                    detail_name_by_id[fid] = f.get('name', '')
                    detail_attr_by_id[fid] = f.get('attr', '')
        detail_fields = []
        for f in st['detailFields']:
            fid = str(f.get('id', ''))
            if isinstance(detail_options, list) and fid and fid not in detail_name_by_id:
                continue
            detail_fields.append({
                'name': str(detail_name_by_id.get(fid, f.get('name')) or '').strip(),
                'selector': f.get('selector', ''),
                'attr': detail_attr_by_id.get(fid, f.get('attr', '')),
            })
        return {
            'container': st['container'],
            'fields': fields,
            'pagination': {
                'enabled': bool(pg_opt.get('enabled')) and bool(st['pagination']),
                'selector': st['pagination'],
                'maxPages': int(pg_opt.get('maxPages') or 1),
                'waitMs': int(pg_opt['waitMs']) if pg_opt.get('waitMs') is not None else 1000,
            },
            'detail': {
                'enabled': bool(detail_opt.get('enabled')) and bool(detail_fields),
                'linkField': str(detail_opt.get('linkField', st['detailLinkField']) or '').strip(),
                'fields': detail_fields,
            },
            'limit': int(options.get('limit') or 0),
            'export': options.get('export') or {},
            'sampleOnly': bool(options.get('sampleOnly')),
            '_expectedSample': options.get('sampleRevision') if not options.get('sampleOnly') else '',
        }

    @staticmethod
    def _wa_google_verification_error(url: str) -> str:
        """Recognize Google's explicit /sorry challenge route without matching body copy."""
        try:
            parsed = urlsplit(str(url or ''))
            host = (parsed.hostname or '').lower().rstrip('.')
            google_host = bool(re.fullmatch(r'(?:[a-z0-9-]+\.)*google\.[a-z]{2,3}(?:\.[a-z]{2})?', host))
            sorry_path = parsed.path.lower() == '/sorry' or parsed.path.lower().startswith('/sorry/')
            if google_host and sorry_path:
                return 'Google 搜索暂时要求完成验证，请在已打开浏览器完成验证后重试'
        except (TypeError, ValueError):
            pass
        return ''

    def _wa_collect_in_session(self, page, context, config: Dict[str, Any]) -> None:
        """在当前会话页面上执行采集（不开浏览器、不导航、不关闭）。结果写入 self._wa_run。

        复用用户已登录的浏览器会话与当前页面。
        """
        rows: List[Dict[str, Any]] = [dict(row) for row in config.get('_resumeRows', [])]
        detail_failures = []
        resume = dict(config.get('_resume') or {})
        snapshot_config = {key: value for key, value in config.items() if not key.startswith('_')}
        columns = self._wa_compute_columns(config)
        with self._wa_lock:
            self._wa_run['columns'] = list(columns)
        try:
            fields = config.get('fields') or []

            def current_snapshot():
                verification_error = self._wa_google_verification_error(page.url)
                if verification_error:
                    raise ValueError(verification_error)
                return read_list(page, config, self._wa_extract_block)
            pagination = config.get('pagination') or {}
            detail = config.get('detail') or {}
            limit = int(config.get('limit') or 0)
            export = config.get('export') or {}

            pg_enabled = bool(pagination.get('enabled'))
            pg_selector = (pagination.get('selector') or '').strip()
            pg_max = int(pagination.get('maxPages') or 1)

            detail_enabled = bool(detail.get('enabled'))
            detail_link_field = detail.get('linkField') or ''
            detail_fields = detail.get('fields') or []

            for failure in config.get('_retryDetails', []):
                if self._wa_should_stop() or not failure.get('url'):
                    detail_failures.append(failure)
                    continue
                try:
                    self._wa_scrape_detail(context, failure['url'], detail_fields, rows[failure['row']])
                except Exception as exc:
                    detail_failures.append({**failure, 'error': str(exc)})
            if not self._wa_should_stop() and resume.get('url') and not resume.get('completed') and page.url != resume['url']:
                page.goto(resume['url'], wait_until='domcontentloaded', timeout=15000)
            current_page = max(0, int(resume.get('page') or 1) - 1)
            skip_rows = int(resume.get('offset') or 0)
            visited = list(resume.get('visited') or [])
            snapshot = None
            if not self._wa_should_stop() and not resume.get('completed'):
                page.wait_for_timeout(300)
                snapshot = current_snapshot()
                expected = config.get('_expectedSample')
                if expected and expected != snapshot.revision:
                    raise ValueError('当前页面、列表或字段已与验证时不同，请返回预期起始页并重新验证样本')
                old = resume.get('sample')
                if skip_rows and (skip_rows > len(snapshot.blocks)
                                  or (resume.get('revision') and resume['revision'] != snapshot.revision)
                                  or (old is not None and snapshot.sample[:len(old)] != old)):
                    raise ValueError('续采页面的内容或登录状态已变化，已保留原结果，请重新验证样本')
                if config.get('sampleOnly'):
                    with self._wa_lock:
                        self._wa_run['sampleRevision'] = snapshot.revision

            while snapshot and not self._wa_should_stop():
                if snapshot.content in visited:
                    raise ValueError('翻页后出现已采集的列表，已保留之前的结果并停止，避免重复录入')
                current_page += 1
                resume = {'url': snapshot.url, 'page': current_page, 'offset': skip_rows,
                          'completed': False, 'sample': snapshot.sample[:3], 'revision': snapshot.revision,
                          'visited': list(visited)}
                with self._wa_lock:
                    self._wa_run['page'] = current_page
                for block_index, block in enumerate(snapshot.blocks):
                    if block_index < skip_rows:
                        continue
                    if self._wa_should_stop():
                        break
                    if limit and len(rows) >= limit:
                        break
                    if page.url != snapshot.url:
                        raise ValueError('当前页面已切换，已停止采集，请核对保留的结果')
                    record = (dict(snapshot.sample[block_index]) if block_index < len(snapshot.sample)
                              else self._wa_extract_block(block, fields))
                    if detail_enabled:
                        href = self._wa_block_link(block, fields, detail_link_field)
                        detail_url = self._wa_abs_url(snapshot.url, href) if href else ''
                        try:
                            self._wa_scrape_detail(context, detail_url, detail_fields, record)
                        except Exception as exc:
                            detail_failures.append({'url': detail_url, 'row': len(rows), 'error': str(exc)})

                    rows.append(record)
                    resume['offset'] = block_index + 1
                    with self._wa_lock:
                        self._wa_run['total'] = len(rows)
                        if len(rows) <= 50:
                            self._wa_run['rows'] = [dict(r) for r in rows]

                if self._wa_should_stop():
                    break
                if limit and len(rows) >= limit:
                    resume['completed'] = True
                    break

                # 翻页
                if not pg_enabled or current_page >= pg_max:
                    resume['completed'] = True
                    break
                if not pg_selector:
                    resume['completed'] = True
                    break
                if not config.get('sampleOnly'):
                    self._wa_save_result(rows, columns, partial=True, config=snapshot_config, resume=resume, detailFailures=detail_failures)
                try:
                    following = next_page(page, config, snapshot, current_snapshot, self._wa_should_stop)
                except Exception as exc:
                    raise ValueError(f'翻页失败，已保留当前结果：{exc}') from exc
                if following is None:
                    resume['completed'] = not self._wa_should_stop()
                    break
                visited.append(snapshot.content)
                skip_rows, snapshot = 0, following

            # 导出
            output_path = ''
            if not has_values(rows):
                if self._wa_should_stop():
                    raise ValueError('采集已停止，未得到可保留的有效内容')
                raise ValueError('没有采集到有效内容，请检查字段选择器或登录状态')
            if not config.get('sampleOnly'):
                self._wa_save_result(rows, columns, partial=bool(detail_failures or self._wa_should_stop()), config=snapshot_config, resume=resume, detailFailures=detail_failures)
            try:
                output_path = self._wa_export(rows, columns, export)
            except Exception as exc:
                with self._wa_lock:
                    self._wa_run['error'] = f'导出失败：{exc}'

            with self._wa_lock:
                if detail_failures:
                    if config.get('sampleOnly') or any(not item['url'] for item in detail_failures):
                        tip = '请检查详情链接和字段后重新验证样本'
                    else:
                        tip = '可在任务中心重试失败项'
                    explanation = f'{len(detail_failures)} 条详情采集失败，{tip}'
                    self._wa_run['error'] = '。'.join(filter(None, [self._wa_run.get('error'), explanation]))
                if self._wa_should_stop():
                    self._wa_run['error'] = '采集已停止，已保留完成的记录'
                self._wa_run['running'] = False
                self._wa_run['stopping'] = False
                self._wa_run['done'] = True
                self._wa_run['success'] = not bool(self._wa_run.get('error'))
                self._wa_run['total'] = len(rows)
                self._wa_run['rows'] = [dict(r) for r in rows[:50]]
                self._wa_run['outputPath'] = output_path
        except Exception as exc:
            if not has_values(rows):
                rows = []
            if rows and not config.get('sampleOnly'):
                try:
                    self._wa_save_result(rows, columns, partial=True, config=snapshot_config, resume=resume, detailFailures=detail_failures)
                except Exception as save_error:
                    exc = RuntimeError(f'{exc}。本机记录保存失败：{save_error}')
            with self._wa_lock:
                self._wa_run['running'] = False
                self._wa_run['stopping'] = False
                self._wa_run['done'] = True
                self._wa_run['success'] = False
                message = public_error(exc)
                self._wa_run['error'] = f'采集异常：{message}'
                self._wa_run['failures'] = [
                    *self._wa_run.get('failures', []), {
                        'input': f'第 {resume.get("page") or 1} 页', 'error': message, 'errorCode': 'COLLECTION_FAILED',
                    },
                ]
                self._wa_run['total'] = len(rows)
                self._wa_run['rows'] = [dict(row) for row in rows[:50]]

    # ------------------------------------------------------------------ #
    # 采集辅助方法
    # ------------------------------------------------------------------ #
    @staticmethod
    def _wa_compute_columns(config: Dict[str, Any]) -> List[str]:
        """计算导出列（列表字段 + 详情字段）。"""
        cols: List[str] = []
        for f in (config.get('fields') or []):
            name = f.get('name')
            if name and name not in cols:
                cols.append(name)
        detail = config.get('detail') or {}
        if detail.get('enabled'):
            for f in (detail.get('fields') or []):
                name = f.get('name')
                if name and name not in cols:
                    cols.append(name)
        return cols

    @staticmethod
    def _wa_extract_block(block, fields: List[Dict[str, Any]]) -> Dict[str, Any]:
        """按字段相对选择器从单个块中取值；单字段失败跳过。"""
        record: Dict[str, Any] = {}
        for field in fields:
            name = field.get('name') or ''
            selector = field.get('selector') or ''
            attr = field.get('attr') or ''
            value = ''
            try:
                if not selector:
                    target = block
                else:
                    target = block.query_selector(selector)
                if target is not None:
                    if attr:
                        value = target.get_attribute(attr) or ''
                    else:
                        value = (target.inner_text() or '').strip()
            except Exception:
                value = ''
            record[name] = value
        return record

    @staticmethod
    def _wa_block_link(block, fields: List[Dict[str, Any]], link_field: str) -> str:
        """取指定字段在块内对应链接的 href。"""
        field = next((f for f in fields if f.get('name') == link_field), None)
        if not field:
            return ''
        selector = field.get('selector') or ''
        try:
            target = block.query_selector(selector) if selector else block
            if target is None:
                return ''
            href = target.get_attribute('href')
            if href:
                return href
            # 若该字段不是链接本身，尝试取其内部 a
            inner = target.query_selector('a')
            if inner is not None:
                return inner.get_attribute('href') or ''
        except Exception:
            return ''
        return ''

    @staticmethod
    def _wa_abs_url(base: str, href: str) -> str:
        """相对链接转绝对链接。"""
        try:
            from urllib.parse import urljoin
            return urljoin(base, href)
        except Exception:
            return href

    def _wa_scrape_detail(self, context, detail_url: str, detail_fields: List[Dict[str, Any]],
                          record: Dict[str, Any]) -> None:
        """在新标签页打开详情链接，抓取详情字段后合并进 record。"""
        if not detail_url:
            raise ValueError('未找到详情链接，请核对入口字段')
        address = urlsplit(detail_url)
        if address.scheme not in {'https', 'http'} or not address.hostname:
            raise ValueError('详情链接不是有效网页地址')
        tab = None
        try:
            tab = context.new_page()
            response = tab.goto(detail_url, wait_until='domcontentloaded', timeout=15000)
            if response and response.status >= 400:
                raise ValueError(f'详情页返回 HTTP {response.status}')
            try:
                tab.wait_for_timeout(300)
            except Exception:
                pass
            matched = 0
            for field in detail_fields:
                name = field.get('name') or ''
                selector = field.get('selector') or ''
                attr = field.get('attr') or ''
                value = ''
                try:
                    target = tab.query_selector(selector) if selector else None
                    if target is not None:
                        matched += 1
                        if attr:
                            value = target.get_attribute(attr) or ''
                        else:
                            value = (target.inner_text() or '').strip()
                except Exception:
                    value = ''
                record[name] = value
            if detail_fields and (not matched or not any(str(record.get(field.get('name')) or '').strip()
                                                          for field in detail_fields)):
                raise ValueError('详情字段未命中，请检查登录状态或字段选择器')
        finally:
            try:
                if tab is not None:
                    tab.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    # 导出
    # ------------------------------------------------------------------ #
    @staticmethod
    def _wa_export(rows: List[Dict[str, Any]], columns: List[str], export: Dict[str, Any]) -> str:
        return export_table(rows, columns, export)

    def _wa_save_result(self, rows, columns, partial=False, **metadata):
        import uuid
        if not has_values(rows):
            return
        store = StateStore(Config.appDataDir)
        result_id = self._wa_run.get('resultId') or uuid.uuid4().hex
        result = {'id': result_id, 'rows': rows, 'columns': columns, 'updatedAt': time.time(), 'partial': partial, **metadata}
        store.save_record('webauto', 'collections', result, Path(Config.appDataDir) / 'webauto' / 'results.json',
                          latest_key='result', summary=self._wa_summary(result))
        with self._wa_lock:
            self._wa_run['resultId'] = result_id
            self._wa_run['failures'] = [{'input': f'第 {item["row"] + 1} 行',
                                         'error': public_error(item['error']), 'errorCode': 'DETAIL_FAILED'}
                                        for item in metadata.get('detailFailures', [])]

    # ------------------------------------------------------------------ #
    # 9. 采集状态（前端轮询）
    # ------------------------------------------------------------------ #
    def webauto_run_status(self):
        """返回采集任务实时状态及预览。"""
        try:
            self._wa_ensure()
            with self._wa_lock:
                st = self._wa_run
                return api_success(
                    running=bool(st['running']),
                    stopping=bool(st['stopping']),
                    done=bool(st['done']),
                    success=bool(st['success']),
                    page=int(st['page']),
                    total=int(st['total']),
                    columns=list(st['columns']),
                    rows=[dict(r) for r in st['rows'][:50]],
                    outputPath=st['outputPath'],
                    error=st['error'],
                    createdAt=st.get('createdAt', 0),
                    resultId=st.get('resultId', ''),
                    sampleRevision=st.get('sampleRevision', ''),
                    failures=list(st.get('failures', [])),
                )
        except Exception as exc:
            return api_error(f'获取采集状态失败：{exc}')

    # ------------------------------------------------------------------ #
    # 10. 停止采集
    # ------------------------------------------------------------------ #
    def _wa_should_stop(self):
        # ContextVars are thread-local. The session thread needs the event
        # belonging to this operation, not its own empty current_context().
        cancel = self._wa_active_cancel
        return self._wa_run_stop.is_set() or (cancel is not None and cancel.is_set())

    def _wa_request_stop_locked(self):
        self._wa_run_stop.set()
        self._wa_run['stopping'] = True
        if self._wa_active_cancel is not None:
            self._wa_active_cancel.set()
        if self._wa_collect_req is not None:
            # The session has not claimed it yet. Do not let this request start
            # after its queued operation has been canceled.
            self._wa_collect_req = None
            self._wa_run.update(running=False, stopping=False, done=True, success=False, error='已取消待开始的采集')

    def webauto_stop(self):
        """请求停止采集；采集线程会先导出当前已收集的结果。"""
        try:
            self._wa_ensure()
            with self._wa_lock:
                if self._wa_run.get('running') and not self._wa_run.get('done'):
                    self._wa_request_stop_locked()
                    return api_success('正在停止采集，完成当前结果导出后结束')
            return api_success('采集已结束')
        except Exception as exc:
            return api_error(f'停止采集失败：{exc}')
