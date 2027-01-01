import { medicineLabel } from '../utils/labels';
import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Facility, Medicine, RefreshJob, RiskAssessment, RiskExplanation, RiskLevel } from '../types/api';
import { DataBadge } from '../components/common/DataBadge';
import { AlertTriangle, Filter, Building2, Pill, RefreshCw } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { isOfficer, scopeFacilities } from '../utils/access';

interface StockoutRiskPageProps {
  onCreateOrder?: (prefill: { facilityId: string; medicineId: string }) => void;
}

export const StockoutRiskPage: React.FC<StockoutRiskPageProps> = ({ onCreateOrder }) => {
  const { user } = useAuth();
  const officer = isOfficer(user);
  const canCreateOrder =
    user?.role.code === 'ADMINISTRATOR' || user?.role.code === 'SUPPLY_CHAIN_MANAGER';
  const [assessments, setAssessments] = useState<RiskAssessment[]>([]);
  const [facilities, setFacilities] = useState<Facility[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [selectedFacility, setSelectedFacility] = useState<string>(() =>
    officer && user?.facility_id ? user.facility_id : '',
  );
  const [selectedRiskLevel, setSelectedRiskLevel] = useState<string>('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState('');
  const [explanation, setExplanation] = useState<RiskExplanation | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState('');
  const [refreshJob, setRefreshJob] = useState<RefreshJob | null>(null);
  const [showRefreshConfirm, setShowRefreshConfirm] = useState(false);
  const [refreshModel, setRefreshModel] = useState<string>('MOVING_AVERAGE_7D');
  const [refreshHorizon, setRefreshHorizon] = useState<number>(30);
  const [refreshError, setRefreshError] = useState('');
  const [startingRefresh, setStartingRefresh] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const completedJobRef = useRef<string | null>(null);

  useEffect(() => {
    if (officer) return;
    if (typeof api.getSettings !== 'function') return;
    let cancelled = false;
    api.getSettings()
      .then((settings) => {
        if (!cancelled && settings?.forecast_default_horizon_days) {
          setRefreshHorizon(settings.forecast_default_horizon_days);
        }
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [officer]);

  useEffect(() => {
    if (officer) return;
    if (typeof api.getLatestRefreshJob !== 'function') return;
    let cancelled = false;
    api.getLatestRefreshJob()
      .then((latest) => {
        if (!cancelled && latest) setRefreshJob(latest);
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [officer]);

  const refreshJobId = refreshJob?.id;
  const refreshJobStatus = refreshJob?.status;

  useEffect(() => {
    if (officer || !refreshJobId || refreshJobStatus !== 'running') return;
    if (typeof api.getLatestRefreshJob !== 'function') return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      api.getLatestRefreshJob()
        .then((latest) => {
          if (cancelled || !latest) return;
          setRefreshJob(latest);
          if (latest.status !== 'running' && completedJobRef.current !== latest.id) {
            completedJobRef.current = latest.id;
            setReloadKey((value) => value + 1);
          }
        })
        .catch(() => undefined);
    }, 500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [officer, refreshJobId, refreshJobStatus]);

  useEffect(() => {
    Promise.all([api.getFacilities(), api.getMedicines()]).then(([fRes, mRes]) => {
      setFacilities(scopeFacilities(user, fRes.data));
      setMedicines(mRes.data);
    });
  }, [user]);

  useEffect(() => {
    setIsLoading(true);
    api
      .getRiskAssessments({
        facility_id: selectedFacility || undefined,
        risk_level: selectedRiskLevel || undefined,
      })
      .then((res) => {
        setAssessments(res.data);
        setError('');
        setIsLoading(false);
      }).catch((err) => {
        setError(err.message || 'Risk assessments could not be loaded.');
        setIsLoading(false);
      });
  }, [selectedFacility, selectedRiskLevel, reloadKey]);

  const startRefresh = async () => {
    if (startingRefresh) return;
    setStartingRefresh(true);
    setRefreshError('');
    try {
      const started = await api.startRefreshJob({
        model_code: refreshModel,
        horizon_days: refreshHorizon,
      });
      completedJobRef.current = null;
      setRefreshJob(started);
      setShowRefreshConfirm(false);
      if (started.status !== 'running') {
        completedJobRef.current = started.id;
        setReloadKey((value) => value + 1);
      }
    } catch (err: any) {
      setRefreshError(err.message || 'Refresh could not be started.');
      if (err?.status === 409 && typeof api.getLatestRefreshJob === 'function') {
        try {
          const latest = await api.getLatestRefreshJob();
          if (latest) setRefreshJob(latest);
        } catch {
          // Keep the conflict message visible even if progress cannot be read.
        }
      }
    } finally {
      setStartingRefresh(false);
    }
  };

  const explainRisk = async (id: string) => {
    setExplainLoading(true);
    setExplainError('');
    setExplanation(null);
    try { setExplanation(await api.getRiskExplanation(id)); }
    catch (err: any) { setExplainError(err.message || 'Risk explanation unavailable.'); }
    finally { setExplainLoading(false); }
  };

  const getFacilityName = (id: string) => facilities.find((f) => f.id === id)?.name || id;
  const getMedicineName = (id: string) => (() => { const medicine = medicines.find((m) => m.id === id); return medicine ? medicineLabel(medicine) : id; })();

  const getRiskBadge = (level: RiskLevel) => {
    switch (level) {
      case 'CRITICAL':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-red-50 text-red-700 border border-red-500/50">CRITICAL</span>;
      case 'HIGH':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-amber-50 text-amber-700 border border-amber-500/50">HIGH</span>;
      case 'MEDIUM':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-yellow-50 text-yellow-700 border border-yellow-500/50">MEDIUM</span>;
      case 'LOW':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-emerald-50 text-emerald-700 border border-emerald-500/50">LOW</span>;
    }
  };

  const renderOrderTiming = (item: { order_by_date?: string | null; order_too_late?: boolean | null }) => {
    if (item.order_too_late === true) {
      return <span className="px-2.5 py-1 rounded text-xs font-bold bg-red-50 text-red-700 border border-red-500/50">Too late to order</span>;
    }
    if (item.order_by_date) {
      return <span className="px-2.5 py-1 rounded text-xs font-bold bg-amber-50 text-amber-700 border border-amber-500/50">Order by {item.order_by_date}</span>;
    }
    return null;
  };

  return (
    <div className="p-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Stockout Risk Assessment Worklist</h2>
          <p className="text-xs text-slate-500 mt-1">
            Deterministic stockout risk analysis based on projected daily inventory trajectories
          </p>
        </div>
        <div className="flex items-center gap-2">
          {!officer && (
            <button
              type="button"
              onClick={() => setShowRefreshConfirm(true)}
              disabled={refreshJob?.status === 'running' || startingRefresh}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-700 text-white text-xs font-semibold hover:bg-indigo-800 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              Refresh all
            </button>
          )}
          <DataBadge type="PREDICTED" label="STOCKOUT RISK TAXONOMY" />
        </div>
      </div>

      {!officer && refreshJob && (
        <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div role="status" className="font-semibold text-slate-900">
              {`${refreshJob.succeeded + refreshJob.failed} of ${refreshJob.total}, ${refreshJob.failed} failed`}
            </div>
            <span className={`px-2 py-0.5 rounded font-semibold ${
              refreshJob.status === 'running'
                ? 'bg-indigo-50 text-indigo-700'
                : refreshJob.status === 'completed'
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-red-50 text-red-700'
            }`}>
              {refreshJob.status === 'running'
                ? 'Refreshing…'
                : refreshJob.status === 'completed'
                  ? 'Refresh complete'
                  : 'Refresh failed'}
            </span>
          </div>
          <p className="text-slate-500">
            Model {refreshJob.model}, horizon {refreshJob.horizon} days, 90-day lookback
          </p>
          {refreshJob.failure_reasons.length > 0 && (
            <div className="pt-2 border-t border-slate-200">
              <p className="font-semibold text-red-700 mb-1">Refresh failures</p>
              <ul className="space-y-1">
                {refreshJob.failure_reasons.map((failure, index) => (
                  <li key={`${failure.facility_id || 'job'}-${failure.medicine_id || index}-${index}`} className="text-red-700">
                    {failure.facility_id && (
                      <span className="font-semibold">
                        {getFacilityName(failure.facility_id)}
                        {failure.medicine_id ? ` · ${getMedicineName(failure.medicine_id)}: ` : ': '}
                      </span>
                    )}
                    <span>{failure.reason}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {refreshError && <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">{refreshError}</p>}

      {!officer && showRefreshConfirm && (
        <div className="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4" role="dialog" aria-label="Confirm refresh all">
          <div className="bg-white rounded-xl shadow-2xl p-6 max-w-md w-full space-y-4">
            <div>
              <h3 className="text-lg font-bold text-slate-900">Refresh all forecasts and risk assessments</h3>
              <p className="text-xs text-slate-500 mt-1">
                Refreshes every active facility-medicine pair with a policy using a 90-day lookback.
                Existing forecasts and risk assessments are kept as history.
              </p>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label htmlFor="refresh-model" className="block font-semibold text-slate-700 mb-1">Model</label>
                <select
                  id="refresh-model"
                  value={refreshModel}
                  onChange={(e) => setRefreshModel(e.target.value)}
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-slate-900"
                >
                  <option value="MOVING_AVERAGE_7D">Moving Average (7 days)</option>
                  <option value="RANDOM_FOREST">Random Forest</option>
                </select>
              </div>
              <div>
                <label htmlFor="refresh-horizon" className="block font-semibold text-slate-700 mb-1">Horizon</label>
                <select
                  id="refresh-horizon"
                  value={refreshHorizon}
                  onChange={(e) => setRefreshHorizon(Number(e.target.value))}
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-slate-900"
                >
                  <option value={7}>7 days</option>
                  <option value={14}>14 days</option>
                  <option value={30}>30 days</option>
                </select>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowRefreshConfirm(false)}
                className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-semibold text-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={startRefresh}
                disabled={startingRefresh}
                className="px-3 py-1.5 rounded-lg bg-indigo-700 text-white text-xs font-semibold disabled:opacity-50"
              >
                Confirm refresh
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Filter Toolbar */}
      <div className="flex flex-wrap items-center gap-4 p-4 rounded-xl bg-white border border-slate-200">
        <div className="flex items-center gap-2 text-xs font-semibold text-slate-500">
          <Filter className="w-4 h-4 text-blue-700" />
          <span>Filters:</span>
        </div>

        <select
          value={selectedFacility}
          onChange={(e) => setSelectedFacility(e.target.value)}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          {!officer && <option value="">All Facilities</option>}
          {facilities.map((f) => (
            <option key={f.id} value={f.id}>
              {f.name}
            </option>
          ))}
        </select>

        <select
          value={selectedRiskLevel}
          onChange={(e) => setSelectedRiskLevel(e.target.value)}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          <option value="">All Risk Severity Levels</option>
          <option value="CRITICAL">CRITICAL (Breach within 5 days)</option>
          <option value="HIGH">HIGH (Breach in 6–10 days)</option>
          <option value="MEDIUM">MEDIUM (Breach in 11–15 days)</option>
          <option value="LOW">LOW (No breach in horizon)</option>
        </select>
      </div>

      {error && <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">{error}</p>}
      {isLoading ? (
        <div className="p-8 text-center text-slate-500 text-xs">Analyzing stockout risk trajectories...</div>
      ) : assessments.length === 0 ? (
        <div className="p-12 text-center bg-white rounded-xl border border-slate-200">
          <AlertTriangle className="w-8 h-8 text-slate-500 mx-auto mb-2" />
          <h4 className="text-sm font-semibold text-slate-700">No Risk Records Found</h4>
          <p className="text-xs text-slate-500 mt-1">No stockout risk assessments match the selected filter criteria.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
              <tr>
                <th className="py-3 px-4">Risk Severity</th>
                <th className="py-3 px-4">Facility</th>
                <th className="py-3 px-4">Medicine</th>
                <th className="py-3 px-4">Current Stock</th>
                <th className="py-3 px-4">Safety Stock</th>
                <th className="py-3 px-4">Days to Breach</th>
                <th className="py-3 px-4">Order Timing</th>
                <th className="py-3 px-4">Order</th>
                <th className="py-3 px-4">Projected Stockout Date</th>
                <th className="py-3 px-4">Classification</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {assessments.map((item) => (
                <tr key={item.id} className="hover:bg-slate-100/40 transition-colors">
                  <td className="py-3 px-4"><div className="flex flex-col items-start gap-2">{getRiskBadge(item.risk_level)}<button onClick={() => explainRisk(item.id)} className="font-semibold text-indigo-700 hover:underline">Explain Risk</button></div></td>
                  <td className="py-3 px-4 font-semibold text-slate-900">
                    <div className="flex items-center gap-1.5">
                      <Building2 className="w-3.5 h-3.5 text-slate-500" />
                      <span>{getFacilityName(item.facility_id)}</span>
                    </div>
                  </td>
                  <td className="py-3 px-4 text-slate-700">
                    <div className="flex items-center gap-1.5">
                      <Pill className="w-3.5 h-3.5 text-blue-700" />
                      <span>{getMedicineName(item.medicine_id)}</span>
                    </div>
                  </td>
                  <td className="py-3 px-4 text-slate-900">
                    <div className="font-bold">{item.inventory_on_hand}</div>
                    {Number(item.expired_quantity || 0) > 0 && (
                      <div className="text-[11px] font-semibold text-red-700">
                        {`Expired stock excluded: ${item.expired_quantity}`}
                      </div>
                    )}
                    {item.transfer_in_quantity != null && Number(item.transfer_in_quantity) > 0 && (
                      <div className="text-[11px] font-semibold text-indigo-700">Incoming by transfer: {item.transfer_in_quantity}</div>
                    )}
                    {item.transfer_out_quantity != null && Number(item.transfer_out_quantity) > 0 && (
                      <div className="text-[11px] font-semibold text-amber-700">Reserved for transfer: {item.transfer_out_quantity}</div>
                    )}
                  </td>
                  <td className="py-3 px-4 text-slate-500">{item.safety_stock}</td>
                  <td className="py-3 px-4 font-bold text-amber-700">
                    {item.days_to_breach !== undefined && item.days_to_breach !== null ? `${item.days_to_breach} days` : 'No breach in horizon'}
                  </td>
                  <td className="py-3 px-4">{renderOrderTiming(item)}</td>
                  <td className="py-3 px-4">
                    {canCreateOrder && (item.order_too_late === true || Boolean(item.order_by_date)) && (
                      <button
                        type="button"
                        onClick={() =>
                          onCreateOrder?.({
                            facilityId: item.facility_id,
                            medicineId: item.medicine_id,
                          })
                        }
                        className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs"
                      >
                        Create order
                      </button>
                    )}
                  </td>
                  <td className="py-3 px-4 text-slate-500">{item.projected_stockout_date || 'N/A'}</td>
                  <td className="py-3 px-4"><DataBadge type="PREDICTED" /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(explainLoading || explainError || explanation) && <div className="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4" role="dialog" aria-label="Risk explanation">
        <div className="bg-white rounded-xl shadow-2xl p-6 max-w-xl w-full max-h-[90vh] overflow-y-auto">
          <div className="flex justify-between items-center mb-4"><h3 className="text-lg font-bold text-slate-900">Explain Risk</h3><button aria-label="Close risk explanation" onClick={() => { setExplanation(null); setExplainError(''); setExplainLoading(false); }} className="text-slate-600 text-xl">×</button></div>
          {explainLoading ? <p role="status">Loading explanation…</p> : explainError ? <p role="alert" className="text-red-700">{explainError}</p> : explanation && <>
            <p className="text-sm font-semibold">{getFacilityName(assessments.find((a) => a.id === explanation.assessment_id)?.facility_id || '')} · {getMedicineName(assessments.find((a) => a.id === explanation.assessment_id)?.medicine_id || '')}</p>
            <div className="grid grid-cols-2 gap-3 my-4 text-xs">
              <p>Current stock: <strong>{explanation.current_stock} units</strong></p><p>Safety stock: <strong>{explanation.safety_stock} units</strong></p>
              {Number(explanation.expired_quantity || 0) > 0 && (
                <p className="font-semibold text-red-700">
                  {`Expired stock excluded: ${explanation.expired_quantity}`}
                </p>
              )}
              <p>Forecasted demand: <strong>{explanation.forecasted_demand} units / {explanation.forecast_days} days</strong></p>
              <p>Projected inventory: <strong>{explanation.projected_inventory} units</strong></p>
              <p>Days to breach: <strong>{explanation.days_to_breach ?? 'Beyond horizon'}</strong></p>
              <p>Projected stockout: <strong>{explanation.projected_stockout_date ?? 'Not projected'}</strong></p>
              <p>Risk: <strong>{explanation.risk_level}</strong></p>
              <p>Confirmed incoming: <strong>{explanation.confirmed_incoming_quantity} units</strong></p>
              {explanation.transfer_in_quantity != null && Number(explanation.transfer_in_quantity) > 0 && (
                <p>Incoming by transfer: {explanation.transfer_in_quantity}</p>
              )}
              {explanation.transfer_out_quantity != null && Number(explanation.transfer_out_quantity) > 0 && (
                <p>Reserved for transfer: {explanation.transfer_out_quantity}</p>
              )}
              {explanation.lead_time_days !== undefined && explanation.lead_time_days !== null && (
                <p>Lead time: <strong>{explanation.lead_time_days} days</strong></p>
              )}
              {explanation.order_too_late === true ? (
                <p>Order timing: <strong>Too late to order</strong></p>
              ) : explanation.order_by_date ? (
                <p>Order timing: <strong>Order by {explanation.order_by_date}</strong></p>
              ) : null}
            </div>
            <div className="border-t border-slate-200 pt-3 space-y-2 text-xs text-slate-700">
              <p><strong>Current situation:</strong> {explanation.current_stock} units on hand against {explanation.safety_stock} safety stock.</p>
              <p><strong>Forecast:</strong> {explanation.forecasted_demand} units over {explanation.forecast_days} days.</p>
              <p><strong>Risk:</strong> {explanation.risk_level}; breach {explanation.projected_breach_date ?? 'not projected in horizon'}.</p>
              <p><strong>Available response:</strong> {explanation.feasible_donor_facility_id ? `${getFacilityName(explanation.feasible_donor_facility_id)} has ${explanation.feasible_donor_surplus} usable units` : 'No feasible donor identified for this planning horizon'}.</p>
              <p><strong>Recommendation:</strong> {explanation.recommended_quantity === null ? 'No pending recommendation' : `${explanation.recommended_quantity} units pending review`}.</p>
              <p><strong>Human action:</strong> {explanation.human_action}</p>
              <p className="text-slate-500">{explanation.note}</p>
            </div>
          </>}
        </div>
      </div>}
    </div>
  );
};
