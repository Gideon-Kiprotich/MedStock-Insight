import React, { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Alert, AlertSeverity, AlertStatus, AlertType, Facility } from '../types/api';
import { DataBadge } from '../components/common/DataBadge';
import { useAuth } from '../context/AuthContext';
import { isOfficer, scopeFacilities } from '../utils/access';
import { ChevronLeft, ChevronRight, Filter, Bell } from 'lucide-react';

const PAGE_SIZE = 25;

interface AlertsPageProps {
  onNavigate?: (tab: string, param?: string) => void;
}

const alertTypeLabels: Record<AlertType, string> = {
  STOCKOUT_RISK: 'Stockout risk',
  EXPIRY: 'Expiry',
  ORDER_OVERDUE: 'Order overdue',
};

function severityBadgeClass(severity: AlertSeverity): string {
  switch (severity) {
    case 'CRITICAL':
      return 'bg-red-50 text-red-700 border-red-500/50';
    case 'HIGH':
      return 'bg-amber-50 text-amber-700 border-amber-500/50';
    case 'MEDIUM':
      return 'bg-yellow-50 text-yellow-700 border-yellow-500/50';
    case 'LOW':
      return 'bg-emerald-50 text-emerald-700 border-emerald-500/50';
  }
}

function statusBadgeClass(status: AlertStatus): string {
  if (status === 'OPEN') return 'bg-red-50 text-red-700 border-red-500/50';
  if (status === 'ACKNOWLEDGED') return 'bg-indigo-50 text-indigo-700 border-indigo-500/50';
  return 'bg-slate-100 text-slate-600 border-slate-300';
}

function relatedPage(alert: Alert): { tab: string; label: string } {
  if (alert.alert_type === 'STOCKOUT_RISK') {
    return { tab: 'risk', label: 'View Stockout Risk' };
  }
  if (alert.alert_type === 'EXPIRY') {
    return { tab: 'batches', label: 'View Batches' };
  }
  return { tab: 'orders', label: 'View Orders' };
}

export const AlertsPage: React.FC<AlertsPageProps> = ({ onNavigate }) => {
  const { user } = useAuth();
  const officer = isOfficer(user);
  const officerFacilityId = officer && user?.facility_id ? user.facility_id : '';

  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [facilities, setFacilities] = useState<Facility[]>([]);
  const [facilityFilter, setFacilityFilter] = useState<string>(officerFacilityId);
  const [typeFilter, setTypeFilter] = useState<string>('');
  const [severityFilter, setSeverityFilter] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [page, setPage] = useState(1);
  const [pagination, setPagination] = useState({
    page: 1,
    page_size: PAGE_SIZE,
    total: 0,
    total_pages: 1,
  });
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [statusMessage, setStatusMessage] = useState('');
  const [acknowledgingId, setAcknowledgingId] = useState<string | null>(null);
  const [acknowledgingAll, setAcknowledgingAll] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (typeof api.getFacilities !== 'function') return;
    let cancelled = false;
    api
      .getFacilities()
      .then((res) => {
        if (cancelled) return;
        setFacilities(scopeFacilities(user, res.data));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [user]);

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setError('');
    const params: {
      facility_id?: string;
      type?: string;
      severity?: string;
      status?: string;
      page: number;
      page_size: number;
    } = {
      page,
      page_size: PAGE_SIZE,
    };
    if (facilityFilter) params.facility_id = facilityFilter;
    if (typeFilter) params.type = typeFilter;
    if (severityFilter) params.severity = severityFilter;
    if (statusFilter) params.status = statusFilter;
    api
      .getAlerts(params)
      .then((res) => {
        if (cancelled) return;
        setAlerts(res.data);
        setPagination(
          res.pagination || {
            page,
            page_size: PAGE_SIZE,
            total: res.data.length,
            total_pages: 1,
          },
        );
      })
      .catch((err: any) => {
        if (cancelled) return;
        setAlerts([]);
        setError(err?.message || 'Failed to load alerts.');
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [facilityFilter, typeFilter, severityFilter, statusFilter, page, reloadKey]);

  const notifyAlertsChanged = () => {
    window.dispatchEvent(new Event('alerts-updated'));
  };

  const acknowledge = async (alertId: string) => {
    if (acknowledgingId) return;
    setAcknowledgingId(alertId);
    setActionError('');
    setStatusMessage('');
    try {
      await api.acknowledgeAlert(alertId);
      setReloadKey((value) => value + 1);
      notifyAlertsChanged();
    } catch (err: any) {
      setActionError(err?.message || 'Failed to acknowledge alert.');
    } finally {
      setAcknowledgingId(null);
    }
  };

  const acknowledgeAll = async () => {
    if (acknowledgingAll) return;
    setAcknowledgingAll(true);
    setActionError('');
    setStatusMessage('');
    const params: {
      facility_id?: string;
      type?: string;
      severity?: string;
      status?: string;
    } = {};
    if (facilityFilter) params.facility_id = facilityFilter;
    if (typeFilter) params.type = typeFilter;
    if (severityFilter) params.severity = severityFilter;
    if (statusFilter) params.status = statusFilter;
    try {
      const result = await api.acknowledgeAllAlerts(params);
      setStatusMessage(`Acknowledged ${result?.acknowledged_count ?? 0} alert(s).`);
      setReloadKey((value) => value + 1);
      notifyAlertsChanged();
    } catch (err: any) {
      setActionError(err?.message || 'Failed to acknowledge alerts.');
    } finally {
      setAcknowledgingAll(false);
    }
  };

  return (
    <div className="p-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Alerts</h2>
          <p className="text-xs text-slate-500 mt-1">
            Operational stockout, expiry and overdue purchase-order alerts
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={acknowledgeAll}
            disabled={acknowledgingAll}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-700 text-white text-xs font-semibold hover:bg-indigo-800 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Bell className="w-3.5 h-3.5" />
            {acknowledgingAll ? 'Acknowledging...' : 'Acknowledge all'}
          </button>
          <DataBadge type="DERIVED" label="OPERATIONAL ALERTS" />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 p-4 rounded-xl bg-white border border-slate-200">
        <div className="flex items-center gap-2 text-xs font-semibold text-slate-500">
          <Filter className="w-4 h-4 text-blue-700" />
          <span>Filters:</span>
        </div>
        <select
          aria-label="Facility filter"
          value={facilityFilter}
          onChange={(event) => {
            setFacilityFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          {!officer && <option value="">All Facilities</option>}
          {facilities.map((facility) => (
            <option key={facility.id} value={facility.id}>
              {facility.name}
            </option>
          ))}
        </select>
        <select
          aria-label="Type filter"
          value={typeFilter}
          onChange={(event) => {
            setTypeFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          <option value="">All Types</option>
          <option value="STOCKOUT_RISK">Stockout risk</option>
          <option value="EXPIRY">Expiry</option>
          <option value="ORDER_OVERDUE">Order overdue</option>
        </select>
        <select
          aria-label="Severity filter"
          value={severityFilter}
          onChange={(event) => {
            setSeverityFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          <option value="">All Severities</option>
          <option value="CRITICAL">Critical</option>
          <option value="HIGH">High</option>
          <option value="MEDIUM">Medium</option>
          <option value="LOW">Low</option>
        </select>
        <select
          aria-label="Status filter"
          value={statusFilter}
          onChange={(event) => {
            setStatusFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          <option value="">All Statuses</option>
          <option value="OPEN">Open</option>
          <option value="ACKNOWLEDGED">Acknowledged</option>
          <option value="RESOLVED">Resolved</option>
        </select>
      </div>

      {statusMessage && (
        <p role="status" className="p-3 rounded-lg bg-emerald-50 text-emerald-700 text-xs">
          {statusMessage}
        </p>
      )}
      {actionError && (
        <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
          {actionError}
        </p>
      )}

      {error ? (
        <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
          {error}
        </p>
      ) : isLoading ? (
        <div className="p-8 text-center text-slate-500 text-xs">Loading alerts...</div>
      ) : alerts.length === 0 ? (
        <div className="p-12 text-center bg-white rounded-xl border border-slate-200">
          <Bell className="w-8 h-8 text-slate-500 mx-auto mb-2" />
          <h4 className="text-sm font-semibold text-slate-700">No Alerts Found</h4>
          <p className="text-xs text-slate-500 mt-1">
            No alerts match the selected filters.
          </p>
        </div>
      ) : (
        <>
          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
                <tr>
                  <th className="py-3 px-4">Severity</th>
                  <th className="py-3 px-4">Type</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Facility</th>
                  <th className="py-3 px-4">Subject</th>
                  <th className="py-3 px-4">Reasons</th>
                  <th className="py-3 px-4">Related</th>
                  <th className="py-3 px-4">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {alerts.map((alert) => {
                  const related = relatedPage(alert);
                  return (
                    <tr key={alert.id} className="hover:bg-slate-100/40 transition-colors">
                      <td className="py-3 px-4">
                        <span
                          className={`px-2 py-0.5 rounded text-xs font-bold border ${severityBadgeClass(alert.severity)}`}
                        >
                          {alert.severity}
                        </span>
                      </td>
                      <td className="py-3 px-4 font-semibold text-slate-900">
                        {alertTypeLabels[alert.alert_type]}
                      </td>
                      <td className="py-3 px-4">
                        <span
                          className={`px-2 py-0.5 rounded text-xs font-bold border ${statusBadgeClass(alert.status)}`}
                        >
                          {alert.status}
                        </span>
                        {alert.status === 'ACKNOWLEDGED' && alert.acknowledged_by_name && (
                          <div className="mt-1 text-[11px] text-slate-500">
                            Acknowledged by {alert.acknowledged_by_name}
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-4 text-slate-700">{alert.facility_name}</td>
                      <td className="py-3 px-4 text-slate-700">
                        <div className="font-medium text-slate-900">
                          {alert.batch_number || alert.purchase_order_reference || alert.medicine_name || alert.subject_key}
                        </div>
                        {alert.alert_type !== 'EXPIRY' && alert.medicine_name && (
                          <div className="text-[11px] text-slate-500">{alert.medicine_name}</div>
                        )}
                        {alert.expiry_date && (
                          <div className="text-[11px] text-slate-500">Expiry {alert.expiry_date}</div>
                        )}
                      </td>
                      <td className="py-3 px-4 text-slate-700">
                        <ul className="space-y-1">
                          {(alert.reasons || []).map((reason, index) => (
                            <li key={`${reason.code}-${index}`}>
                              <span className="block">{reason.message}</span>
                              <span className="text-[10px] font-semibold text-slate-500">{reason.code}</span>
                            </li>
                          ))}
                        </ul>
                      </td>
                      <td className="py-3 px-4">
                        <a
                          href={`#${related.tab}`}
                          onClick={(event) => {
                            event.preventDefault();
                            onNavigate?.(related.tab);
                          }}
                          className="text-indigo-700 font-semibold hover:text-indigo-900"
                        >
                          {related.label}
                        </a>
                      </td>
                      <td className="py-3 px-4">
                        {alert.status === 'OPEN' && (
                          <button
                            type="button"
                            onClick={() => acknowledge(alert.id)}
                            disabled={acknowledgingId === alert.id}
                            className="px-3 py-1.5 rounded-lg bg-indigo-50 hover:bg-indigo-100 text-indigo-700 border border-indigo-200 text-xs font-semibold disabled:opacity-50"
                          >
                            {acknowledgingId === alert.id ? 'Acknowledging...' : 'Acknowledge'}
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span>
              Page {page} of {pagination.total_pages} ({pagination.total} alerts)
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setPage((value) => Math.max(1, value - 1))}
                disabled={page <= 1}
                className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-semibold inline-flex items-center gap-1 disabled:opacity-50"
              >
                <ChevronLeft className="w-3.5 h-3.5" />
                Previous page
              </button>
              <button
                type="button"
                onClick={() => setPage((value) => value + 1)}
                disabled={page >= pagination.total_pages}
                className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-semibold inline-flex items-center gap-1 disabled:opacity-50"
              >
                Next page
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
