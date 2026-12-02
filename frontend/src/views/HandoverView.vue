<template>
  <section class="page handover-page" data-testid="handover-page">
    <header class="page-head">
      <div>
        <h2>班组交接台</h2>
        <p class="page-desc">
          原班导出本班钻进交接包 → 接班按原交接号登记回次实收（实收单）→ 原班补报核准更正 →
          地层复核凭接件回执或已核补报提交，实际进尺只计一次。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="handover-refresh" type="button" :disabled="loading" @click="reload">
          {{ loading ? '刷新中…' : '刷新状态' }}
        </button>
        <button class="btn primary" data-testid="open-create-package" type="button" @click="showCreatePkg = true">
          原班导出新交接包
        </button>
        <button
          class="btn"
          :class="{ danger: resetArmed }"
          data-testid="handover-reset"
          type="button"
          @click="armReset"
        >
          {{ resetArmed ? '再点一次确认重置场景' : '重置第12回次场景' }}
        </button>
      </div>
    </header>

    <p v-if="loadError" class="error-text" role="alert" data-testid="handover-load-error">{{ loadError }}</p>
    <div
      v-if="message"
      class="banner"
      :class="message.kind === 'ok' ? 'banner-ok' : 'banner-err'"
      role="status"
      data-testid="handover-message"
    >
      <span>{{ message.text }}</span>
      <button class="banner-close" type="button" aria-label="关闭提示" @click="message = null">×</button>
    </div>

    <!-- 流程步骤 -->
    <ol class="stepper" data-testid="handover-stepper">
      <li v-for="step in steps" :key="step.key" class="step" :class="{ done: step.done, active: step.active }">
        <span class="step-dot">{{ step.done ? '✓' : step.index }}</span>
        <div class="step-text">
          <strong>{{ step.title }}</strong>
          <small>{{ step.desc }}</small>
        </div>
      </li>
    </ol>

    <div v-if="!state" class="empty-state">正在载入交接台状态…</div>

    <template v-if="state">
      <!-- 指标卡 -->
      <div class="stat-row handover-stats">
        <article class="stat-card">
          <span class="stat-label">交接包</span>
          <strong class="stat-value">{{ state.packages.length }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">正式接件回执</span>
          <strong class="stat-value">{{ state.receipts.length }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">接件簿累计（只计一次）</span>
          <strong class="stat-value">{{ cum.receipt_book_total_m.toFixed(1) }}<em>m</em></strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">第12回次权威累计（含归档18.4）</span>
          <strong class="stat-value">{{ cum.authoritative_total_m.toFixed(1) }}<em>m</em></strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">地层复核采用累计</span>
          <strong class="stat-value">{{ cum.review_adoption_total_m.toFixed(1) }}<em>m</em></strong>
        </article>
      </div>

      <div class="desk-grid">
        <div class="desk-main">
          <!-- 交接包与文件 -->
          <section class="panel" data-testid="package-section">
            <div class="panel-head">
              <h3>① 原班交接包与回次文件</h3>
              <span class="panel-hint">下载/查看只记事件，不等于正式签收；按原交接号可随时恢复同一次交接</span>
            </div>
            <div v-for="pkg in state.packages" :key="pkg.id" class="pkg-card" :data-testid="`package-${pkg.id}`">
              <div class="pkg-head">
                <div>
                  <strong class="pkg-no" data-testid="package-no">{{ pkg.交接号 }}</strong>
                  <span class="badge" :class="badgeClass(pkg.status)">{{ pkg.交接状态 || pkg.status }}</span>
                  <span v-if="pkg.abnormal" class="badge badge-warn">异常待核</span>
                </div>
                <div class="pkg-meta">
                  <span>钻孔 {{ pkg.钻孔编号 }}</span>
                  <span>{{ pkg.班次 }}</span>
                  <span>原班 {{ pkg.原班经办人 }}</span>
                  <span>发出 {{ pkg.发出时间 }}</span>
                </div>
              </div>
              <div class="table-scroll">
                <table class="data-table compact">
                  <thead>
                    <tr>
                      <th>回次</th><th>交接文件</th><th>交接进尺</th><th>文件送达</th>
                      <th>接件状态</th><th>补报更正</th><th>复核采用</th><th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="item in pkg.items" :key="item.file_id" :data-testid="`item-${pkg.id}-${item.round_no}`">
                      <td>{{ item.round_label }}</td>
                      <td class="file-name" :title="item.file_id">{{ item.file_name }}<br /><small>{{ item.file_id }}</small></td>
                      <td><strong>{{ Number(item.depth_m).toFixed(1) }}m</strong></td>
                      <td>
                        <span :class="['badge', item.desk_received ? 'badge-ok' : 'badge-muted']">
                          {{ item.file_status }}
                        </span>
                      </td>
                      <td>
                        <span :class="['badge', receiptBadgeClass(item.receipt_status)]">{{ item.receipt_status }}</span>
                        <div v-if="item.receipt_no" class="ref-no">{{ item.receipt_no }}</div>
                      </td>
                      <td>
                        <span :class="['badge', supplementBadgeClass(item.supplement_status)]">{{ item.supplement_status || '—' }}</span>
                        <div v-if="item.supplement_no" class="ref-no">{{ item.supplement_no }}</div>
                      </td>
                      <td>
                        <span v-if="item.adopted_depth_m != null">{{ item.adoption_source === 'receipt' ? '回执' : '补报' }} {{ Number(item.adopted_depth_m).toFixed(1) }}m</span>
                        <span v-else>—</span>
                        <div v-if="item.review_no" class="ref-no">{{ item.review_no }}</div>
                      </td>
                      <td class="row-actions">
                        <button class="link" type="button" :data-testid="`download-${item.round_no}`"
                                :disabled="busy === 'download'" @click="downloadFile(pkg, item)">下载文件</button>
                        <button class="link" type="button" @click="viewFile(item)">查看内容</button>
                        <button class="link" type="button" :data-testid="`recover-${item.round_no}`"
                                @click="recoverPackage(pkg.交接号)">按原号恢复</button>
                        <button class="link danger-link" type="button" :data-testid="`borrow-${item.round_no}`"
                                @click="borrowFile(item)">新包借用此文件</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-if="recovery" class="recovery-box" data-testid="recovery-result">
                <strong>按原号恢复成功：</strong>
                交接号 {{ recovery.package.交接号 }}，状态 {{ recovery.package.交接状态 }}，
                含 {{ recovery.package.items.length }} 个回次文件；
                文件校验 SHA256：<code>{{ recovery.package.items[0].sha256?.slice(0, 24) }}…</code>
                （下载响应丢失后直接重新请求本号即可取回同一次交接）
              </div>
            </div>
          </section>

          <!-- 接班台登记 -->
          <section class="panel" data-testid="receipt-form-section">
            <div class="panel-head">
              <h3>② 接班台：按原交接号登记回次实收</h3>
              <span class="panel-hint">核对 14 米、签收时间与实际经办人；登记后暂停向钻探日志/地层复核传播确认</span>
            </div>
            <form class="receipt-form" data-testid="receipt-form" @submit.prevent="submitReceipt('sign')">
              <label>原交接号
                <input v-model="receiptForm.handover_no" data-testid="receipt-handover-no" />
              </label>
              <label>回次
                <input v-model.number="receiptForm.round_no" type="number" min="1" data-testid="receipt-round" />
              </label>
              <label>实收进尺(m)
                <input v-model="receiptForm.received_depth_m" type="number" step="0.1" data-testid="receipt-received" />
              </label>
              <label>实际采用量(m)
                <input v-model="receiptForm.used_depth_m" type="number" step="0.1" data-testid="receipt-used" />
              </label>
              <label>签收时间
                <input v-model="receiptForm.signed_at" type="datetime-local" step="1" data-testid="receipt-signed-at" />
              </label>
              <label>实际经办人
                <input v-model="receiptForm.handler" data-testid="receipt-handler" placeholder="接班人姓名" />
              </label>
              <label class="check-label">
                <input v-model="receiptForm.includes_late_anomaly" type="checkbox" data-testid="receipt-includes-late" />
                实际采用量已包含迟到异常/13.5更正
              </label>
              <label class="span-2">备注（须说明实际用到的量及是否包含迟到异常）
                <textarea v-model="receiptForm.note" rows="2" data-testid="receipt-note"></textarea>
              </label>
              <div class="form-actions span-2">
                <button class="btn" type="button" data-testid="check-eligibility" @click="checkEligibility()">核对第12回次能否领用</button>
                <button class="btn primary" type="submit" data-testid="register-receipt" :disabled="busy === 'receipt'">
                  {{ busy === 'receipt' ? '提交中…' : '正式签收登记（按14米受理）' }}
                </button>
                <button class="btn warn" type="button" data-testid="suspend-round" :disabled="busy === 'receipt'"
                        @click="submitReceipt('suspend')">
                  挂起第12回次（等13.5核清）
                </button>
              </div>
            </form>
            <div v-if="eligibility" class="eligibility-box" data-testid="eligibility-box">
              <p><strong>领用核对：</strong>{{ eligibility.verdict }}</p>
              <p class="muted">
                文件 {{ eligibility.file_depth_m }}m（{{ eligibility.file_status }}）；
                补报：{{ eligibility.supplement ? `${eligibility.supplement.核清状态} / 更正 ${eligibility.supplement.更正进尺_m}m` : '无' }}；
                回执：{{ eligibility.receipt ? `${eligibility.receipt.回执号}（${eligibility.receipt.接件状态}）` : '尚无正式实收' }}
              </p>
              <ul v-if="eligibility.warnings?.length" class="warn-list">
                <li v-for="(w, i) in eligibility.warnings" :key="i">{{ w }}</li>
              </ul>
            </div>
          </section>

          <!-- 接件簿 -->
          <section class="panel" data-testid="receipt-book-section">
            <div class="panel-head">
              <h3>③ 接件簿 / 本班实收单</h3>
              <span class="panel-hint">一笔接件只算一次第12回次进尺；重复提交按原号返回原回执</span>
              <RouterLink class="link" to="/drilling_log">从本班钻探日志查看 →</RouterLink>
            </div>
            <div class="table-scroll">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>回执号</th><th>原交接号</th><th>回次</th><th>实收</th><th>采用量</th>
                    <th>含迟到异常</th><th>签收时间</th><th>经办人</th><th>状态</th><th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="r in state.receipts" :key="r.id" class="clickable-row" :data-testid="`receipt-row-${r.id}`"
                      @click="selectedReceipt = r">
                    <td class="link-cell">{{ r.回执号 }}</td>
                    <td>{{ r.原交接号 }}</td>
                    <td>{{ r.钻进回次 }}</td>
                    <td>{{ r.实收进尺_m }}m</td>
                    <td><strong>{{ r.实际采用量_m }}m</strong></td>
                    <td>{{ r.是否包含迟到异常 ? '是' : '否' }}</td>
                    <td>{{ r.签收时间 }}</td>
                    <td>{{ r.实际经办人 }}</td>
                    <td><span :class="['badge', receiptBadgeClass(r.接件状态)]">{{ r.接件状态 }}</span></td>
                    <td class="row-actions" @click.stop>
                      <button class="link" type="button" data-testid="republish-receipt"
                              @click="republishReceipt(r)">按原号重提恢复</button>
                      <button v-if="r.接件状态 === '挂起待核' || (r.接件状态 !== '已采用' && canonicalSupplement?.verified && r.实际采用量_m !== canonicalSupplement?.verified_depth_m)"
                              class="link" type="button" data-testid="confirm-135"
                              @click="confirmAfterVerify(r)">核清后确认{{ canonicalSupplement?.verified_depth_m ?? 13.5 }}m</button>
                    </td>
                  </tr>
                  <tr v-if="!state.receipts.length">
                    <td colspan="10" class="empty-state">接件簿暂无正式实收记录；查看/下载事件不会出现在这里，也不能当作已签</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <!-- 原班补报 -->
          <section class="panel" data-testid="supplement-section">
            <div class="panel-head">
              <h3>④ 原班补报：14.0m → 13.5m 更正（附异常说明）</h3>
            </div>
            <div v-for="s in state.supplements" :key="s.id" class="supp-card" :data-testid="`supplement-${s.id}`">
              <div class="supp-head">
                <strong>{{ s.补报号 }}</strong>
                <span :class="['badge', supplementBadgeClass(s.核清状态 || s.status)]">{{ s.status }} / {{ s.核清状态 }}</span>
                <span class="muted">原交接 {{ s.原交接号 }} · {{ s.钻进回次 }}</span>
              </div>
              <div class="supp-grid">
                <div><label>原报进尺</label><span>{{ s.原报进尺_m }}m</span></div>
                <div><label>更正进尺</label><strong class="depth-down">{{ s.更正进尺_m }}m（差 {{ s.差异_m }}m）</strong></div>
                <div><label>补报人/时间</label><span>{{ s.补报人 }} · {{ s.补报时间 }}</span></div>
                <div><label>受理</label><span>{{ s.受理人 || '—' }} · {{ s.受理时间 || '—' }}</span></div>
                <div class="span-2"><label>异常说明</label><span>{{ s.异常说明 }}</span></div>
                <div v-if="s.verified" class="span-2"><label>核清结论</label>
                  <span>{{ s.核清人 }} · {{ s.核清时间 }}：{{ s.核清意见 }}（核准采用 {{ s.verified_depth_m }}m）</span>
                </div>
              </div>
              <div class="form-actions">
                <button v-if="s.status === '已补报'" class="btn" type="button" data-testid="accept-supplement"
                        :disabled="busy === 'supplement'" @click="acceptSupplement(s.补报号)">受理补报</button>
                <button v-if="!s.verified" class="btn primary" type="button" data-testid="verify-supplement"
                        :disabled="busy === 'supplement'" @click="verifySupplement(s.补报号)">
                  原班核准 {{ s.更正进尺_m }}m 更正（核清）
                </button>
                <span v-else class="badge badge-ok">已核清，可作为地层复核采用来源</span>
              </div>
            </div>
          </section>

          <!-- 地层复核 -->
          <section class="panel" data-testid="review-section">
            <div class="panel-head">
              <h3>⑤ 地层划分提交复核（从关联回执/补报取实际进尺）</h3>
              <RouterLink class="link" to="/stratum_layer">前往地层划分模块 →</RouterLink>
            </div>
            <form class="review-form" data-testid="review-form" @submit.prevent="submitReview">
              <label>地层记录
                <select v-model.number="reviewForm.stratum_id" data-testid="review-stratum">
                  <option v-for="s in state.strata" :key="s.id" :value="s.id">
                    {{ s.层序编号 }} / {{ s.所属钻孔 }} / {{ s.岩土名称 }}
                  </option>
                </select>
              </label>
              <label>采用来源
                <select v-model="reviewForm.source" data-testid="review-source">
                  <option value="auto">自动（有回执取回执14；无回执取已核补报13.5）</option>
                  <option value="receipt">按原接件回执（接班已收的旧 14 米）</option>
                  <option value="supplement">按已核补报（核准的 13.5 米，首次采用）</option>
                </select>
              </label>
              <label>复核人（编录员）
                <input v-model="reviewForm.reviewer" data-testid="reviewer" />
              </label>
              <label class="span-2">复核说明
                <input v-model="reviewForm.note" placeholder="例如：凭回执定位原班异常，核对后按回执采用14米" data-testid="review-note" />
              </label>
              <div class="form-actions span-2">
                <button class="btn primary" type="submit" data-testid="submit-review" :disabled="busy === 'review'">
                  {{ busy === 'review' ? '提交中…' : '提交地层复核' }}
                </button>
                <span class="muted">提示：补报仅受理未核清时，「补报来源」会被拒绝；无正式回执时「回执来源」会被拒绝（下载不算签收）</span>
              </div>
            </form>
            <div class="table-scroll">
              <table class="data-table">
                <thead>
                  <tr><th>复核号</th><th>原交接号</th><th>采用来源</th><th>实际采用</th><th>关联回执</th><th>关联补报</th><th>复核人/时间</th><th>说明</th></tr>
                </thead>
                <tbody>
                  <tr v-for="v in state.reviews" :key="v.id" :data-testid="`review-row-${v.id}`">
                    <td>{{ v.复核号 }}</td>
                    <td>{{ v.原交接号 }}</td>
                    <td>
                      <span :class="['badge', v.采用来源 === 'receipt' ? 'badge-blue' : 'badge-purple']">
                        {{ v.采用来源 === 'receipt' ? '回执·旧14米' : '补报·已核13.5' }}
                      </span>
                    </td>
                    <td><strong>{{ v.实际采用进尺_m }}m</strong></td>
                    <td>{{ v.回执号 || '—' }}</td>
                    <td>{{ v.补报号 || '—' }}</td>
                    <td>{{ v.复核人 }}<br /><small>{{ v.复核时间 }}</small></td>
                    <td class="review-desc">{{ v.采用来源说明 }}</td>
                  </tr>
                  <tr v-if="!state.reviews.length">
                    <td colspan="8" class="empty-state">尚未提交地层复核；两个状态（有正式回执 / 仅下载+已核补报）可分别提交并对照累计</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </div>

        <!-- 右侧对照栏 -->
        <aside class="desk-side">
          <section class="panel side-panel" data-testid="cumulative-panel">
            <h3>接件簿 × 该次累计对照</h3>
            <div v-for="r in cum.rounds" :key="`${r.handover_no}-${r.round_no}`" class="round-cum">
              <div class="round-cum-head">
                <strong>{{ r.round_label }}</strong>
                <span class="muted">{{ r.handover_no }}</span>
              </div>
              <dl class="cum-list">
                <div><dt>交接文件量</dt><dd>{{ r.file_depth_m }}m（{{ r.file_status }}）</dd></div>
                <div><dt>查看/下载事件</dt><dd>{{ r.download_events }} 次（不计签收）</dd></div>
                <div><dt>接件簿合计</dt><dd>{{ r.receipt_total_m }}m（台账 {{ r.ledger_count }} 条）</dd></div>
                <div><dt>补报更正</dt>
                  <dd v-if="r.supplement">{{ r.supplement.更正进尺_m }}m / {{ r.supplement.核清状态 }}</dd>
                  <dd v-else>—</dd>
                </div>
                <div><dt>有效复核采用</dt>
                  <dd v-if="r.effective_review">{{ r.effective_review.实际采用进尺_m }}m（{{ r.effective_review.复核号 }}）</dd>
                  <dd v-else>尚未复核</dd>
                </div>
                <div class="authoritative"><dt>该回次权威量</dt><dd>{{ r.authoritative_depth_m }}m</dd></div>
                <div class="basis"><dt>依据</dt><dd>{{ r.authority_basis }}</dd></div>
              </dl>
            </div>
            <div class="totals-box">
              <div><span>已归档冻结（第1~11回次）</span><strong>{{ cum.archived_total_m.toFixed(1) }}m / {{ cum.archived_round_count }} 回次</strong></div>
              <div><span>钻探日志原报累计</span><strong>{{ cum.drilling_log_original_total_m.toFixed(1) }}m</strong></div>
              <div><span>接件簿累计</span><strong>{{ cum.receipt_book_total_m.toFixed(1) }}m</strong></div>
              <div><span>复核采用累计</span><strong>{{ cum.review_adoption_total_m.toFixed(1) }}m</strong></div>
              <div class="total-main"><span>钻孔权威累计</span><strong>{{ cum.authoritative_total_m.toFixed(1) }}m</strong></div>
            </div>
            <p class="rule-note">{{ cum.rule }}</p>
            <details class="archived-list">
              <summary>已归档回次（{{ cum.archived_round_count }}）— 补报不可覆盖</summary>
              <ul>
                <li v-for="a in cum.archived_rounds" :key="a.id">
                  {{ a.钻进回次 }}：{{ a.进尺深度 }} · {{ a.归档状态 }}
                </li>
              </ul>
            </details>
          </section>

          <section class="panel side-panel" data-testid="event-log">
            <h3>交接事件流水</h3>
            <ol class="event-list">
              <li v-for="(e, i) in events" :key="`${e.at}-${i}`" :data-kind="e.kind">
                <span class="event-at">{{ e.at }}</span>
                <span :class="['event-kind', `kind-${e.kind}`]">{{ eventKindLabel(e.kind) }}</span>
                <span class="event-msg">{{ e.message }}</span>
              </li>
            </ol>
          </section>

          <section class="panel side-panel guide-panel">
            <h3>两种提交状态怎么走</h3>
            <ol class="guide-list">
              <li><b>状态一（已正式签收14米）：</b>登记接件 → 直接「提交地层复核」选回执来源，复核写明采用旧 14 米；原班事后核准 13.5 不改变本笔回执口径。</li>
              <li><b>状态二（仅查看下载、未实收）：</b>先由原班核准 13.5 → 复核选补报来源，13.5 成为首次采用；下载记录不会被当作签收。</li>
              <li><b>等待路线：</b>补报受理未核清时可挂起第12回次；核清后在同一回执上「确认13.5m」，再接续复核，接件始终只有一笔。</li>
              <li>任何响应丢失都按原交接号/原回执号恢复；重复提交返回原单，累计不重复。</li>
            </ol>
            <RouterLink class="btn" to="/drilling_log">打开钻探日志详情关联</RouterLink>
          </section>
        </aside>
      </div>
    </template>

    <!-- 实收单弹窗 -->
    <div v-if="selectedReceipt" class="modal-backdrop" data-testid="receipt-modal" @click.self="selectedReceipt = null">
      <div class="modal wide-modal">
        <h3>接班实收单 — {{ selectedReceipt.回执号 }}</h3>
        <div class="receipt-sheet">
          <div class="sheet-row"><label>原交接号</label><span>{{ selectedReceipt.原交接号 }}</span></div>
          <div class="sheet-row"><label>钻孔 / 回次</label><span>{{ selectedReceipt.钻孔编号 }} · {{ selectedReceipt.钻进回次 }}</span></div>
          <div class="sheet-row"><label>实收进尺</label><strong data-testid="sheet-received">{{ selectedReceipt.实收进尺_m }}m（交接文件 {{ selectedReceipt.文件编号 }}）</strong></div>
          <div class="sheet-row"><label>实际用到的量</label><strong data-testid="sheet-used">{{ selectedReceipt.实际采用量_m }}m</strong></div>
          <div class="sheet-row"><label>是否包含迟到异常</label><span data-testid="sheet-late">{{ selectedReceipt.是否包含迟到异常 ? '是' : '否（迟到异常尚未计入）' }}</span></div>
          <div class="sheet-row"><label>签收时间</label><span data-testid="sheet-signed-at">{{ selectedReceipt.签收时间 }}</span></div>
          <div class="sheet-row"><label>实际经办人</label><span data-testid="sheet-handler">{{ selectedReceipt.实际经办人 }}</span></div>
          <div class="sheet-row"><label>接件状态</label><span>{{ selectedReceipt.接件状态 }}</span></div>
          <div class="sheet-row"><label>备注</label><span>{{ selectedReceipt.备注说明 || '—' }}</span></div>
          <div v-if="selectedReceipt.迟到异常说明" class="sheet-row"><label>原班异常说明</label><span>{{ selectedReceipt.迟到异常说明 }}</span></div>
          <div class="sheet-history">
            <h4>处理记录</h4>
            <ul>
              <li v-for="(h, i) in selectedReceipt.history || []" :key="i">{{ h.at }} · {{ h.action }} · {{ h.actor }}：{{ h.detail }}</li>
            </ul>
          </div>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="republishReceipt(selectedReceipt)">按原号重提（模拟响应丢失恢复）</button>
          <button class="btn primary" type="button" @click="selectedReceipt = null">关闭实收单</button>
        </div>
      </div>
    </div>

    <!-- 文件内容弹窗 -->
    <div v-if="fileView" class="modal-backdrop" data-testid="file-modal" @click.self="fileView = null">
      <div class="modal wide-modal">
        <h3>交接文件内容 — {{ fileView.name }}</h3>
        <pre class="file-pre" data-testid="file-content">{{ fileView.content }}</pre>
        <div class="page-actions">
          <button class="btn primary" type="button" @click="fileView = null">关闭</button>
        </div>
      </div>
    </div>

    <!-- 导出新交接包弹窗 -->
    <div v-if="showCreatePkg" class="modal-backdrop" data-testid="create-package-modal" @click.self="showCreatePkg = false">
      <form class="modal" data-testid="create-package-form" @submit.prevent="submitCreatePackage">
        <h3>原班导出本班钻进交接包</h3>
        <label class="create-field"><span>钻孔编号</span><input v-model="pkgForm.borehole_no" data-testid="pkg-borehole" required /></label>
        <label class="create-field"><span>班次</span><input v-model="pkgForm.shift" data-testid="pkg-shift" required /></label>
        <label class="create-field"><span>原班经办人</span><input v-model="pkgForm.out_handler" data-testid="pkg-out-handler" required /></label>
        <label class="create-field"><span>接班经办人</span><input v-model="pkgForm.in_handler" data-testid="pkg-in-handler" /></label>
        <div class="pkg-round-row">
          <label class="create-field"><span>回次</span><input v-model.number="pkgForm.round_no" type="number" data-testid="pkg-round" /></label>
          <label class="create-field"><span>进尺(m)</span><input v-model="pkgForm.depth_m" type="number" step="0.1" data-testid="pkg-depth" /></label>
          <label class="create-field"><span>岩芯采取率</span><input v-model="pkgForm.core_recovery" data-testid="pkg-recovery" /></label>
        </div>
        <p class="muted">新包生成全新文件编号；若填写/借用第12回次已收件文件，服务端将拒绝，防止同一份文件被新交接复用。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreatePkg = false">取消</button>
          <button class="btn primary" type="submit" data-testid="create-package-submit" :disabled="busy === 'package'">
            {{ busy === 'package' ? '导出中…' : '导出交接包' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  acceptSupplement as apiAcceptSupplement,
  confirmReceipt,
  createPackage,
  downloadRoundFile,
  fetchEligibility,
  fetchHandoverState,
  fetchPackage,
  registerReceipt,
  resetHandoverScenario,
  submitStratumReview,
  verifySupplement as apiVerifySupplement,
  type HandoverState,
} from '@/api/handover'

const HNO_FALLBACK = 'HJ-ZK01-20261202-01'
const route = useRoute()

const state = ref<HandoverState | null>(null)
const loading = ref(false)
const loadError = ref('')
const busy = ref('')
const message = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)
const resetArmed = ref(false)
const eligibility = ref<any>(null)
const selectedReceipt = ref<any>(null)
const fileView = ref<{ name: string; content: string } | null>(null)
const recovery = ref<any>(null)
const showCreatePkg = ref(false)

const receiptForm = ref({
  handover_no: HNO_FALLBACK,
  round_no: 12,
  received_depth_m: '14',
  used_depth_m: '14',
  includes_late_anomaly: false,
  handler: '李海峰',
  signed_at: '',
  note: '现场确认原14米文件可用于本次交接，据此受理；迟到异常（13.5米更正）尚未核清，未计入本笔接件',
})

const reviewForm = ref({ stratum_id: 4, source: 'auto', reviewer: '陈录', note: '' })

const pkgForm = ref({
  borehole_no: 'ZK-01',
  shift: '夜班（16:00-24:00）',
  out_handler: '赵三班',
  in_handler: '孙四',
  round_no: 13,
  depth_m: '2.2',
  core_recovery: '95%',
})

let resetTimer: ReturnType<typeof setTimeout> | undefined

function flash(kind: 'ok' | 'err', text: string) {
  message.value = { kind, text }
}

async function reload() {
  loading.value = true
  loadError.value = ''
  try {
    state.value = await fetchHandoverState()
    if (!reviewForm.value.stratum_id && state.value.strata.length) {
      reviewForm.value.stratum_id = Number(state.value.strata[0].id)
    }
    await checkEligibility(true)
    // 从钻探日志详情「打开实收单」深链进入时，自动弹出对应实收单
    const wantedReceipt = route.query.receipt
    if (wantedReceipt && state.value) {
      const target = state.value.receipts.find(
        (r) => r.回执号 === wantedReceipt || String(r.id) === String(wantedReceipt),
      )
      if (target) selectedReceipt.value = target
    }
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '交接台状态读取失败'
  } finally {
    loading.value = false
  }
}

async function armReset() {
  if (!resetArmed.value) {
    resetArmed.value = true
    resetTimer = setTimeout(() => { resetArmed.value = false }, 4000)
    return
  }
  if (resetTimer) clearTimeout(resetTimer)
  resetArmed.value = false
  busy.value = 'reset'
  try {
    const res = await resetHandoverScenario()
    if (!res.ok) {
      flash('err', res.message || '重置失败')
    } else {
      flash('ok', res.message || '场景已重置')
      selectedReceipt.value = null
      recovery.value = null
      await reload()
    }
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '重置失败')
  } finally {
    busy.value = ''
  }
}

async function checkEligibility(silent = false) {
  const hno = receiptForm.value.handover_no.trim() || HNO_FALLBACK
  const rn = Number(receiptForm.value.round_no) || 12
  try {
    eligibility.value = await fetchEligibility(hno, rn)
  } catch {
    if (!silent) flash('err', '领用核对失败：原交接号或回次不存在')
    eligibility.value = null
  }
}

async function submitReceipt(mode: 'sign' | 'suspend') {
  busy.value = 'receipt'
  try {
    const body: Record<string, unknown> = {
      handover_no: receiptForm.value.handover_no.trim(),
      round_no: Number(receiptForm.value.round_no),
      received_depth_m: Number(receiptForm.value.received_depth_m),
      used_depth_m: Number(receiptForm.value.used_depth_m),
      includes_late_anomaly: receiptForm.value.includes_late_anomaly,
      handler: receiptForm.value.handler.trim(),
      note: receiptForm.value.note,
      mode,
    }
    if (receiptForm.value.signed_at) {
      // datetime-local 的值形如 2026-12-02T18:02，统一成后端可读格式
      body.signed_at = receiptForm.value.signed_at.replace('T', ' ')
    }
    const res = await registerReceipt(body)
    if (!res.ok) {
      flash('err', res.message || '接件登记被拒绝')
      return
    }
    flash('ok', res.message || '接件已登记')
    if (res.receipt) selectedReceipt.value = res.receipt
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '接件登记失败')
  } finally {
    busy.value = ''
  }
}

async function republishReceipt(r: any) {
  busy.value = 'receipt'
  try {
    const res = await registerReceipt({
      handover_no: r.原交接号,
      round_no: r.回次序号,
      idempotency_key: r.idempotency_key,
    })
    if (!res.ok) {
      flash('err', res.message || '按原号恢复失败')
      return
    }
    flash('ok', res.duplicated
      ? `响应丢失恢复：已按原号返回原回执 ${res.receipt?.回执号}，累计未重复推进`
      : res.message || '接件已登记')
    if (res.receipt) selectedReceipt.value = res.receipt
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '恢复失败')
  } finally {
    busy.value = ''
  }
}

async function confirmAfterVerify(r: any) {
  busy.value = 'receipt'
  try {
    const target = canonicalSupplement.value?.verified_depth_m ?? 13.5
    const res = await confirmReceipt(r.回执号, {
      used_depth_m: target,
      includes_late_anomaly: true,
      handler: r.实际经办人,
      note: '13.5米更正已核清，同一回执确认实际采用量',
    })
    if (!res.ok) {
      flash('err', res.message || '确认失败')
      return
    }
    flash('ok', res.message || '回执已确认')
    selectedReceipt.value = res.receipt ?? selectedReceipt.value
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '确认失败')
  } finally {
    busy.value = ''
  }
}

async function downloadFile(pkg: any, item: any) {
  busy.value = 'download'
  try {
    const name = await downloadRoundFile(pkg.交接号, item.round_no)
    flash('ok', `已下载 ${name}；下载事件已记账，但不构成正式签收`)
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '下载失败')
  } finally {
    busy.value = ''
  }
}

function viewFile(item: any) {
  fileView.value = { name: item.file_name, content: item.content || '（文件内容未留存，请重新下载）' }
}

async function recoverPackage(handoverNo: string) {
  busy.value = 'recover'
  try {
    const res = await fetchPackage(handoverNo)
    recovery.value = res
    flash('ok', `已按原交接号 ${handoverNo} 找回同一次交接（${res.package.items.length} 个回次文件）`)
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '按原号恢复失败')
  } finally {
    busy.value = ''
  }
}

async function borrowFile(item: any) {
  busy.value = 'package'
  try {
    const res = await createPackage({
      borehole_no: state.value?.scenario.borehole_no ?? 'ZK-01',
      shift: '借用测试班',
      out_handler: '测试经办人',
      reuse_file_id: item.file_id,
    })
    if (res.ok) {
      flash('ok', res.message || '交接包已创建')
      await reload()
    } else {
      flash('err', `借用被拦截（${res.code ?? 'rule'}）：${res.message}`)
    }
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = ''
  }
}

async function submitCreatePackage() {
  busy.value = 'package'
  try {
    const res = await createPackage({
      borehole_no: pkgForm.value.borehole_no,
      shift: pkgForm.value.shift,
      out_handler: pkgForm.value.out_handler,
      in_handler: pkgForm.value.in_handler,
      rounds: [{
        round_no: Number(pkgForm.value.round_no),
        depth_m: Number(pkgForm.value.depth_m),
        core_recovery: pkgForm.value.core_recovery,
      }],
    })
    if (!res.ok) {
      flash('err', res.message || '导出失败')
      return
    }
    flash('ok', res.message || '交接包已导出')
    showCreatePkg.value = false
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '导出失败')
  } finally {
    busy.value = ''
  }
}

async function acceptSupplement(no: string) {
  busy.value = 'supplement'
  try {
    const res = await apiAcceptSupplement(no, { acceptor: '李海峰' })
    if (!res.ok) flash('err', res.message || '受理失败')
    else { flash('ok', res.message || '补报已受理'); await reload() }
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '受理失败')
  } finally {
    busy.value = ''
  }
}

async function verifySupplement(no: string) {
  busy.value = 'supplement'
  try {
    const res = await apiVerifySupplement(no, { verifier: '周建国', opinion: '异常说明与现场量测记录核对一致，核准更正' })
    if (!res.ok) flash('err', res.message || '核准失败')
    else { flash('ok', res.message || '更正已核清'); await reload() }
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '核准失败')
  } finally {
    busy.value = ''
  }
}

async function submitReview() {
  busy.value = 'review'
  try {
    const source = reviewForm.value.source
    const res = await submitStratumReview({
      stratum_id: Number(reviewForm.value.stratum_id),
      handover_no: receiptForm.value.handover_no.trim() || HNO_FALLBACK,
      round_no: Number(receiptForm.value.round_no) || 12,
      source,
      reviewer: reviewForm.value.reviewer,
      note: reviewForm.value.note,
      idempotency_key: `UI-REVIEW-${source}-${reviewForm.value.stratum_id}`,
    })
    if (!res.ok) {
      flash('err', res.message || '复核提交被拒绝')
      return
    }
    flash('ok', res.message || '地层复核已提交')
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '复核提交失败')
  } finally {
    busy.value = ''
  }
}

// ---- 派生展示 ----
const cum = computed(() => state.value?.cumulative ?? {
  rounds: [], archived_total_m: 0, drilling_log_original_total_m: 0,
  receipt_book_total_m: 0, review_adoption_total_m: 0, authoritative_total_m: 0,
  archived_round_count: 0, archived_rounds: [], rule: '',
})

const canonicalSupplement = computed(() => {
  const list = state.value?.supplements ?? []
  return list.find((s) => s.补报号 === state.value?.scenario.supplement_no) ?? list[0] ?? null
})

const events = computed(() => {
  const all: any[] = []
  for (const pkg of state.value?.packages ?? []) {
    for (const e of pkg.events ?? []) all.push({ ...e, handover_no: pkg.交接号 })
  }
  return all.sort((a, b) => String(a.at).localeCompare(String(b.at)))
})

const steps = computed(() => {
  const s = state.value
  const hasReceipt = (s?.receipts.length ?? 0) > 0
  const adopted = (s?.receipts ?? []).some((r) => r.接件状态 === '已采用') || (s?.reviews.length ?? 0) > 0
  const verified = (s?.supplements ?? []).some((x) => x.verified)
  return [
    { key: 'export', index: 1, title: '原班导出交接包', desc: '含第12回次14米文件', done: true, active: false },
    { key: 'deliver', index: 2, title: '文件完整送达接班台', desc: '查看/下载有记录，未签收', done: true, active: !hasReceipt },
    { key: 'receipt', index: 3, title: '按原号登记实收单', desc: '14米/签收时间/经办人', done: hasReceipt, active: hasReceipt && !adopted },
    { key: 'supplement', index: 4, title: '补报13.5米受理核清', desc: '附迟到异常说明', done: verified, active: hasReceipt && !verified },
    { key: 'review', index: 5, title: '地层复核提交采用', desc: '回执14 或 已核补报13.5', done: adopted, active: adopted },
  ]
})

function badgeClass(status: string): string {
  const map: Record<string, string> = {
    已发出: 'badge-blue', 已导出: 'badge-muted', 已接件: 'badge-ok', 已关闭: 'badge-muted',
    已登记: 'badge-blue', 挂起待核: 'badge-warn', 已核对: 'badge-blue', 已采用: 'badge-ok',
    已补报: 'badge-muted', 已受理: 'badge-warn', 已核清: 'badge-ok', 已驳回: 'badge-err',
    已复核: 'badge-ok', 已归档: 'badge-muted', 已提交: 'badge-blue',
    已送达: 'badge-ok', 未实收: 'badge-warn',
  }
  return map[status] ?? 'badge-muted'
}
function receiptBadgeClass(status: string): string {
  return badgeClass(status || '未实收')
}
function supplementBadgeClass(status: string | null | undefined): string {
  if (!status) return 'badge-muted'
  if (status.includes('已核清')) return 'badge-ok'
  if (status.includes('受理') || status.includes('待核清')) return 'badge-warn'
  if (status.includes('驳回')) return 'badge-err'
  return 'badge-muted'
}
function eventKindLabel(kind: string): string {
  return ({
    export: '导出', deliver: '送达', view: '查看', download: '下载',
    receipt_sign: '签收', receipt_suspend: '挂起', receipt_confirm: '确认',
    supplement_create: '补报', supplement_accept: '受理', supplement_verify: '核准',
    stratum_review: '复核', generic_action: '动作',
  } as Record<string, string>)[kind] ?? kind
}

onMounted(reload)
</script>

<style scoped>
.handover-page { padding-bottom: 40px; }
.handover-stats { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
.stat-value em { font-size: 13px; font-style: normal; color: var(--muted); margin-left: 2px; }

.banner { display: flex; align-items: flex-start; gap: 10px; padding: 10px 14px; border-radius: 8px; margin: 10px 0; font-size: 13px; line-height: 1.6; }
.banner-ok { background: #e7f4ec; border: 1px solid #b7dcc4; color: #16503a; }
.banner-err { background: #fdeceb; border: 1px solid #f3c2bd; color: #8a1f16; }
.banner-close { margin-left: auto; border: none; background: none; font-size: 18px; cursor: pointer; color: inherit; }

.stepper { display: flex; gap: 8px; list-style: none; padding: 0; margin: 14px 0 18px; flex-wrap: wrap; }
.step { display: flex; align-items: center; gap: 8px; background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 8px 12px; flex: 1; min-width: 150px; }
.step-dot { width: 26px; height: 26px; border-radius: 50%; background: #e4e9e5; color: #50665e; display: grid; place-items: center; font-weight: 700; font-size: 13px; flex-shrink: 0; }
.step.done .step-dot { background: #175849; color: #fff; }
.step.active { border-color: #ab6e29; box-shadow: 0 0 0 2px rgba(171, 110, 41, 0.15); }
.step-text { display: flex; flex-direction: column; }
.step-text strong { font-size: 13px; }
.step-text small { font-size: 11px; color: var(--muted); }

.desk-grid { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 16px; align-items: start; }
.desk-main { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.desk-side { display: flex; flex-direction: column; gap: 16px; position: sticky; top: 12px; }
@media (max-width: 1180px) { .desk-grid { grid-template-columns: 1fr; } .desk-side { position: static; } }

.panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
.side-panel { padding: 14px; }
.panel-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.panel-head h3 { margin: 0; font-size: 16px; }
.panel-hint { font-size: 12px; color: var(--muted); }
.panel-head .link { margin-left: auto; font-size: 12px; }

.pkg-card { border: 1px solid #dce4de; border-radius: 10px; padding: 12px; margin-bottom: 12px; background: #fbfdfb; }
.pkg-head { display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.pkg-no { font-size: 15px; margin-right: 8px; }
.pkg-meta { display: flex; gap: 12px; flex-wrap: wrap; font-size: 12px; color: var(--muted); margin-top: 4px; }
.file-name { max-width: 260px; }
.ref-no { font-size: 11px; color: var(--muted); margin-top: 2px; font-family: monospace; }
.compact th, .compact td { padding: 7px 8px; font-size: 12px; }

.badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-warn { background: #fef3c7; color: #92400e; }
.badge-err { background: #fee2e2; color: #991b1b; }
.badge-blue { background: #dbeafe; color: #1e40af; }
.badge-purple { background: #ede9fe; color: #5b21b6; }
.badge-muted { background: #e5e7eb; color: #4b5563; }

.danger-link { color: #b42318; }
.btn.warn { background: #fff7ed; border-color: #d97706; color: #92400e; }
.btn.danger { background: #b42318; border-color: #b42318; color: #fff; }

.recovery-box { margin-top: 10px; padding: 10px 12px; background: #f0f7ff; border: 1px solid #bfdbfe; border-radius: 8px; font-size: 12px; line-height: 1.7; }
.recovery-box code { word-break: break-all; }

.receipt-form, .review-form { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 12px; }
.receipt-form label, .review-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.receipt-form input, .review-form input, .review-form select, .pkg-round-row input {
  font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; color: #192e27; background: #fff;
}
.receipt-form .check-label { flex-direction: row; align-items: center; gap: 8px; color: #344e40; font-size: 13px; grid-column: span 1; }
.span-2 { grid-column: span 2; }
.form-actions { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.eligibility-box { margin-top: 12px; padding: 10px 12px; background: #f6f9f4; border: 1px solid #cfdbd5; border-radius: 8px; font-size: 13px; line-height: 1.7; }
.eligibility-box p { margin: 2px 0; }
.muted { color: var(--muted); font-size: 12px; }
.warn-list { margin: 6px 0 0; padding-left: 18px; color: #92400e; font-size: 12px; }

.clickable-row { cursor: pointer; }
.clickable-row:hover { background: #f0f7f2; }
.link-cell { font-family: monospace; font-size: 12px; }
.review-desc { max-width: 320px; font-size: 12px; color: #4b5563; line-height: 1.6; }

.supp-card { border: 1px solid #e3d9c2; background: #fffdf7; border-radius: 10px; padding: 12px; }
.supp-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.supp-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 14px; font-size: 13px; }
.supp-grid label { display: block; font-size: 11px; color: var(--muted); }
.depth-down { color: #b42318; }

.round-cum { border-bottom: 1px dashed var(--border); padding: 8px 0; }
.round-cum-head { display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 6px; }
.cum-list { margin: 0; }
.cum-list > div { display: flex; justify-content: space-between; gap: 8px; font-size: 12px; padding: 2px 0; }
.cum-list dt { color: var(--muted); flex-shrink: 0; }
.cum-list dd { margin: 0; text-align: right; }
.cum-list .authoritative dt, .cum-list .authoritative dd { font-weight: 700; color: #16503a; font-size: 13px; }
.cum-list .basis dd { color: var(--muted); font-size: 11px; }
.totals-box { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.totals-box div { display: flex; justify-content: space-between; font-size: 12px; border-bottom: 1px dotted var(--border); padding-bottom: 4px; }
.totals-box .total-main { font-size: 15px; color: #163e32; border-bottom: none; margin-top: 4px; }
.rule-note { font-size: 11px; color: var(--muted); line-height: 1.7; margin: 10px 0; }
.archived-list summary { cursor: pointer; font-size: 12px; font-weight: 600; }
.archived-list ul { margin: 8px 0 0; padding-left: 18px; font-size: 12px; color: #4b5563; line-height: 1.9; }

.event-list { list-style: none; margin: 0; padding: 0; max-height: 320px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.event-list li { display: grid; grid-template-columns: 132px 52px 1fr; gap: 6px; font-size: 11px; line-height: 1.5; padding-bottom: 6px; border-bottom: 1px solid #f0f2f5; }
.event-at { color: var(--muted); font-family: monospace; }
.event-kind { border-radius: 4px; text-align: center; height: fit-content; padding: 1px 0; font-weight: 600; }
.kind-download, .kind-view { background: #e5e7eb; color: #374151; }
.kind-receipt_sign { background: #dcfce7; color: #166534; }
.kind-receipt_suspend { background: #fef3c7; color: #92400e; }
.kind-receipt_confirm { background: #dbeafe; color: #1e40af; }
.kind-supplement_create, .kind-supplement_accept { background: #fef3c7; color: #92400e; }
.kind-supplement_verify { background: #dcfce7; color: #166534; }
.kind-stratum_review { background: #ede9fe; color: #5b21b6; }
.kind-deliver, .kind-export { background: #dbeafe; color: #1e40af; }
.event-msg { color: #374151; }

.guide-panel h3 { font-size: 15px; margin: 0 0 8px; }
.guide-list { margin: 0 0 12px; padding-left: 18px; font-size: 12px; line-height: 1.8; color: #344e40; }
.guide-panel .btn { display: inline-block; text-decoration: none; font-size: 13px; }

.wide-modal { max-width: 720px; }
.receipt-sheet { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 16px; margin: 12px 0; }
.sheet-row { display: flex; flex-direction: column; gap: 2px; font-size: 13px; }
.sheet-row label { font-size: 11px; color: var(--muted); }
.sheet-row:nth-child(4), .sheet-row:nth-child(9), .sheet-row:nth-child(10) { grid-column: span 2; }
.sheet-history { grid-column: span 2; background: #f6f9f4; border-radius: 8px; padding: 10px; }
.sheet-history h4 { margin: 0 0 6px; font-size: 13px; }
.sheet-history ul { margin: 0; padding-left: 18px; font-size: 12px; line-height: 1.8; color: #4b5563; }
.file-pre { background: #1e293b; color: #d7e3da; border-radius: 8px; padding: 14px; font-size: 12px; line-height: 1.7; white-space: pre-wrap; word-break: break-all; max-height: 56vh; overflow: auto; }
.pkg-round-row { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px; }
@media (max-width: 720px) {
  .receipt-form, .review-form { grid-template-columns: 1fr; }
  .span-2, .check-label { grid-column: span 1; }
  .receipt-sheet { grid-template-columns: 1fr; }
  .sheet-row:nth-child(4), .sheet-row:nth-child(9), .sheet-row:nth-child(10), .sheet-history { grid-column: span 1; }
  .event-list li { grid-template-columns: 1fr; }
}
</style>
