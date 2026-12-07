export interface QualityCheck {
  key: string;
  status: 'PASS' | 'FAIL' | 'WARN';
  message: string;
}

export interface QualityAssessment {
  status: 'PASS' | 'FAIL' | 'NEEDS_REVIEW';
  score: number;
  failed_checks: number;
  warnings: number;
  checks: QualityCheck[];
  policy_snapshot?: Record<string, unknown>;
}

const SHA_RE = /^[0-9a-fA-F]{7,40}$/;
const REPORT_TYPES = new Set(['test_report', 'test_result', 'test_results']);

export function assessArtifactQuality(
  artifactType: string | null | undefined,
  uri: string | null | undefined,
  commitSha?: string | null,
  metadata?: Record<string, unknown> | null,
  policy?: Record<string, unknown> | null
): QualityAssessment {
  const kind = String(artifactType || '').trim().toLowerCase().replace(/-/g, '_');
  const meta = metadata && typeof metadata === 'object' ? metadata : {};
  const pol = policy && typeof policy === 'object' ? policy : {};
  const checks: QualityCheck[] = [];

  let uriOk = false;
  try {
    const parsed = new URL(String(uri || '').trim());
    const scheme = parsed.protocol.replace(/:$/, '').toLowerCase();
    uriOk =
      ['https', 'http', 'git', 'ssh'].includes(scheme) &&
      Boolean(parsed.host || scheme === 'git' || scheme === 'ssh');
  } catch {
    uriOk = false;
  }

  checks.push({
    key: 'uri',
    status: uriOk ? 'PASS' : 'FAIL',
    message: uriOk ? '交付地址格式有效' : '交付地址必须是有效的 HTTP(S)、Git 或 SSH URI',
  });

  if (['git_commit', 'commit', 'source_commit'].includes(kind) || Boolean(pol.require_commit_sha)) {
    const valid = SHA_RE.test(String(commitSha || '').trim());
    checks.push({
      key: 'commit_sha',
      status: valid ? 'PASS' : 'FAIL',
      message: valid
        ? 'Commit SHA 格式有效'
        : 'Git Commit 类型或项目策略要求提供 7-40 位十六进制 Commit SHA',
    });
  }

  const summary =
    meta.test_summary && typeof meta.test_summary === 'object'
      ? (meta.test_summary as Record<string, unknown>)
      : meta;
  const total = summary.total;
  const passed = summary.passed;
  const failed = summary.failed;
  const validNumbers =
    typeof total === 'number' &&
    Number.isInteger(total) &&
    total >= 0 &&
    typeof passed === 'number' &&
    Number.isInteger(passed) &&
    passed >= 0 &&
    typeof failed === 'number' &&
    Number.isInteger(failed) &&
    failed >= 0;
  const validCounts = validNumbers && (total as number) > 0 && (passed as number) + (failed as number) === total;

  if (REPORT_TYPES.has(kind)) {
    checks.push({
      key: 'test_summary',
      status: validCounts ? 'PASS' : 'FAIL',
      message: validCounts
        ? '测试汇总数据完整且数量一致'
        : '测试报告必须包含 total、passed、failed 非负整数，total 大于 0 且 passed + failed = total',
    });
    if (validCounts) {
      checks.push({
        key: 'test_result',
        status: failed === 0 ? 'PASS' : 'WARN',
        message: failed === 0 ? '没有失败用例' : `存在 ${failed} 个失败用例，需要审核人员确认`,
      });
    }
  }

  const coverage = meta.coverage_percent;
  if (coverage !== undefined && coverage !== null) {
    const validCoverage = typeof coverage === 'number' && !Number.isNaN(coverage) && coverage >= 0 && coverage <= 100;
    checks.push({
      key: 'coverage_percent',
      status: validCoverage ? 'PASS' : 'FAIL',
      message: validCoverage ? '覆盖率数值有效' : 'coverage_percent 必须是 0 到 100 之间的数字',
    });
  }

  const minimum = pol.min_coverage_percent;
  if (typeof minimum === 'number' && REPORT_TYPES.has(kind)) {
    const validMin = typeof coverage === 'number' && !Number.isNaN(coverage) && coverage >= 0 && coverage <= 100;
    const ok = validMin && (coverage as number) >= minimum;
    checks.push({
      key: 'policy_min_coverage',
      status: ok ? 'PASS' : 'FAIL',
      message: ok ? `覆盖率达到项目要求（${minimum}%）` : `项目要求覆盖率至少为 ${minimum}%`,
    });
  }

  const maxFailed = pol.max_failed_tests;
  if (typeof maxFailed === 'number' && REPORT_TYPES.has(kind)) {
    const ok = validCounts && (failed as number) <= maxFailed;
    checks.push({
      key: 'policy_max_failed_tests',
      status: ok ? 'PASS' : 'FAIL',
      message: ok
        ? `失败用例数未超过项目上限（${maxFailed}）`
        : `失败用例数超过项目上限（${maxFailed}）或测试汇总缺失`,
    });
  }

  const failedChecks = checks.filter((c) => c.status === 'FAIL').length;
  const warnings = checks.filter((c) => c.status === 'WARN').length;
  const score = checks.length ? Math.round((100 * (checks.length - failedChecks)) / checks.length) : 100;

  return {
    status: failedChecks ? 'FAIL' : warnings ? 'NEEDS_REVIEW' : 'PASS',
    score,
    failed_checks: failedChecks,
    warnings,
    checks,
  };
}
