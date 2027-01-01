import { medicineLabel } from '../utils/labels';
import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type {
  Facility,
  Medicine,
  NumericValue,
  OrderSuggestion,
  PurchaseOrder,
  PurchaseOrderStatus,
  SupplierPerformanceRow,
} from '../types/api';
import { DataBadge } from '../components/common/DataBadge';
import { useAuth } from '../context/AuthContext';
import { isOfficer, scopeFacilities } from '../utils/access';
import { inputDate } from '../utils/date';
import {
  ArrowLeft,
  Building2,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Filter,
  Pill,
  Plus,
  RefreshCw,
  XCircle,
} from 'lucide-react';

export interface OrderPrefill {
  facilityId: string;
  medicineId: string;
  expectedDate?: string;
}

interface OrdersPageProps {
  initialPrefill?: OrderPrefill | null;
  onPrefillConsumed?: () => void;
}

const PAGE_SIZE = 25;
const OPEN_STATUSES: PurchaseOrderStatus[] = ['CONFIRMED', 'PARTIALLY_RECEIVED'];

function generateClientRequestKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `receive-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function metricText(value: NumericValue | null | undefined): string {
  if (value === null || value === undefined) return 'n/a';
  return String(value);
}

function statusLabel(status: PurchaseOrderStatus): string {
  return status.replace(/_/g, ' ');
}

export const OrdersPage: React.FC<OrdersPageProps> = ({ initialPrefill, onPrefillConsumed }) => {
  const { user } = useAuth();
  const officer = isOfficer(user);
  const canManage =
    user?.role.code === 'ADMINISTRATOR' || user?.role.code === 'SUPPLY_CHAIN_MANAGER';
  const officerFacilityId = officer && user?.facility_id ? user.facility_id : '';

  const [facilities, setFacilities] = useState<Facility[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [supplierNames, setSupplierNames] = useState<string[]>([]);
  const [refsLoaded, setRefsLoaded] = useState(false);
  const [refsError, setRefsError] = useState('');

  const [activeView, setActiveView] = useState<'list' | 'performance'>('list');
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [pagination, setPagination] = useState({ page: 1, page_size: PAGE_SIZE, total: 0, total_pages: 1 });
  const [page, setPage] = useState(1);
  const [selectedStatus, setSelectedStatus] = useState('');
  const [supplierFilter, setSupplierFilter] = useState('');
  const [selectedFacility, setSelectedFacility] = useState<string>(officerFacilityId);
  const [overdueFilter, setOverdueFilter] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);

  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const [selectedOrder, setSelectedOrder] = useState<PurchaseOrder | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [actionError, setActionError] = useState('');

  const [showNewOrder, setShowNewOrder] = useState(false);
  const [newFacilityId, setNewFacilityId] = useState('');
  const [newMedicineId, setNewMedicineId] = useState('');
  const [newSupplier, setNewSupplier] = useState('');
  const [newQuantity, setNewQuantity] = useState('');
  const [newExpectedDate, setNewExpectedDate] = useState('');
  const [suggestion, setSuggestion] = useState<OrderSuggestion | null>(null);
  const [suggestionLoading, setSuggestionLoading] = useState(false);
  const [suggestionError, setSuggestionError] = useState('');
  const [submittingNewOrder, setSubmittingNewOrder] = useState(false);
  const [newOrderError, setNewOrderError] = useState('');

  const [showChangeDate, setShowChangeDate] = useState(false);
  const [changeDateValue, setChangeDateValue] = useState('');
  const [changingDate, setChangingDate] = useState(false);

  const [cancelDialogOpen, setCancelDialogOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState('');
  const [cancelSending, setCancelSending] = useState(false);

  const [closeShortDialogOpen, setCloseShortDialogOpen] = useState(false);
  const [closeShortSending, setCloseShortSending] = useState(false);

  const [receiveOpen, setReceiveOpen] = useState(false);
  const [receiveQty, setReceiveQty] = useState('');
  const [receiveDate, setReceiveDate] = useState(inputDate(new Date()));
  const [receiveBatchNumber, setReceiveBatchNumber] = useState('');
  const [receiveExpiryDate, setReceiveExpiryDate] = useState('');
  const [receiveItemId, setReceiveItemId] = useState('');
  const [receiveKey, setReceiveKey] = useState('');
  const [receiveError, setReceiveError] = useState('');
  const [receiveSending, setReceiveSending] = useState(false);

  const [performanceRows, setPerformanceRows] = useState<SupplierPerformanceRow[]>([]);
  const [performanceLoading, setPerformanceLoading] = useState(false);
  const [performanceError, setPerformanceError] = useState('');
  const [performancePage, setPerformancePage] = useState(1);
  const [performanceTotalPages, setPerformanceTotalPages] = useState(1);

  const prefillHandled = useRef<OrderPrefill | null>(null);

  // Load reference data before the order list so names are available immediately.
  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.getFacilities(),
      api.getMedicines(),
      typeof api.getSupplierNames === 'function'
        ? api.getSupplierNames().catch(() => [])
        : Promise.resolve([]),
    ])
      .then(([facilityRes, medicineRes, names]) => {
        if (cancelled) return;
        setFacilities(scopeFacilities(user, facilityRes.data));
        setMedicines(medicineRes.data);
        setSupplierNames(names);
        if (officer && user?.facility_id) setSelectedFacility(user.facility_id);
        setRefsLoaded(true);
      })
      .catch((err: any) => {
        if (cancelled) return;
        setRefsError(err?.message || 'Failed to load facilities and medicines.');
        setRefsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [user, officer]);

  useEffect(() => {
    if (!refsLoaded) return;
    let cancelled = false;
    setIsLoading(true);
    setError('');
    api
      .getPurchaseOrders({
        facility_id: selectedFacility || undefined,
        status: selectedStatus || undefined,
        supplier_name: supplierFilter.trim() || undefined,
        overdue: overdueFilter === '' ? undefined : overdueFilter === 'true',
        page,
        page_size: PAGE_SIZE,
      })
      .then((res) => {
        if (cancelled) return;
        setOrders(res.data);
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
        setError(err?.message || 'Failed to load purchase orders.');
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refsLoaded, selectedFacility, selectedStatus, supplierFilter, overdueFilter, page, reloadKey]);

  useEffect(() => {
    if (!initialPrefill) return;
    if (prefillHandled.current === initialPrefill) return;
    prefillHandled.current = initialPrefill;
    setNewFacilityId(initialPrefill.facilityId);
    setNewMedicineId(initialPrefill.medicineId);
    setNewExpectedDate(initialPrefill.expectedDate || '');
    setNewSupplier('');
    setNewQuantity('');
    setSuggestion(null);
    setSuggestionError('');
    setNewOrderError('');
    setShowNewOrder(true);
    onPrefillConsumed?.();
  }, [initialPrefill, onPrefillConsumed]);

  useEffect(() => {
    if (!showNewOrder || !newFacilityId || !newMedicineId) {
      setSuggestion(null);
      setSuggestionError('');
      setSuggestionLoading(false);
      return;
    }
    let cancelled = false;
    setSuggestionLoading(true);
    setSuggestionError('');
    setSuggestion(null);
    api
      .getOrderSuggestion(newFacilityId, newMedicineId)
      .then((result) => {
        if (cancelled) return;
        setSuggestion(result);
        setNewQuantity(String(Number(result.suggested_quantity)));
      })
      .catch((err: any) => {
        if (cancelled) return;
        setSuggestion(null);
        setSuggestionError(err?.message || 'Order suggestion is unavailable.');
      })
      .finally(() => {
        if (!cancelled) setSuggestionLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [showNewOrder, newFacilityId, newMedicineId]);

  useEffect(() => {
    if (activeView !== 'performance' || selectedOrderId) return;
    let cancelled = false;
    setPerformanceLoading(true);
    setPerformanceError('');
    api
      .getSupplierPerformance({
        facility_id: selectedFacility || undefined,
        page: performancePage,
        page_size: 50,
      })
      .then((res) => {
        if (cancelled) return;
        setPerformanceRows(res.data);
        setPerformanceTotalPages(res.pagination?.total_pages || 1);
      })
      .catch((err: any) => {
        if (cancelled) return;
        setPerformanceError(err?.message || 'Failed to load supplier performance.');
      })
      .finally(() => {
        if (!cancelled) setPerformanceLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeView, selectedFacility, performancePage, selectedOrderId]);

  const getFacilityName = (id: string) => facilities.find((facility) => facility.id === id)?.name || id;
  const getMedicineName = (id: string) => {
    const medicine = medicines.find((item) => item.id === id);
    return medicine ? medicineLabel(medicine) : id;
  };

  const getStatusBadge = (status: PurchaseOrderStatus) => {
    switch (status) {
      case 'CONFIRMED':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-amber-50 text-amber-700 border border-amber-500/50">CONFIRMED</span>;
      case 'PARTIALLY_RECEIVED':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-indigo-50 text-indigo-700 border border-indigo-500/50">PARTIALLY RECEIVED</span>;
      case 'RECEIVED':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-emerald-50 text-emerald-700 border border-emerald-500/50">RECEIVED</span>;
      case 'CANCELLED':
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-slate-100 text-slate-500 border border-slate-200">CANCELLED</span>;
      default:
        return <span className="px-2.5 py-1 rounded text-xs font-bold bg-slate-100 text-slate-600 border border-slate-200">{statusLabel(status)}</span>;
    }
  };

  const overdueBadge = (order: PurchaseOrder) =>
    order.overdue ? (
      <span className="px-2.5 py-1 rounded text-xs font-bold bg-red-50 text-red-700 border border-red-500/50">
        Overdue
      </span>
    ) : null;

  const resetDetailForms = () => {
    setShowChangeDate(false);
    setChangeDateValue('');
    setCancelDialogOpen(false);
    setCancelReason('');
    setCloseShortDialogOpen(false);
    setReceiveOpen(false);
    setReceiveKey('');
    setReceiveError('');
    setReceiveSending(false);
    setReceiveQty('');
    setReceiveExpiryDate('');
    setReceiveBatchNumber('');
    setReceiveItemId('');
  };

  const openOrder = async (id: string) => {
    setSelectedOrderId(id);
    setSelectedOrder(null);
    setDetailLoading(true);
    setDetailError('');
    setActionError('');
    resetDetailForms();
    try {
      setSelectedOrder(await api.getPurchaseOrder(id));
    } catch (err: any) {
      setDetailError(err?.message || 'Failed to load purchase order.');
    } finally {
      setDetailLoading(false);
    }
  };

  const closeDetail = () => {
    setSelectedOrderId(null);
    setSelectedOrder(null);
    setDetailError('');
    setActionError('');
    resetDetailForms();
  };

  const openNewOrder = () => {
    setNewFacilityId('');
    setNewMedicineId('');
    setNewSupplier('');
    setNewQuantity('');
    setNewExpectedDate('');
    setSuggestion(null);
    setSuggestionError('');
    setNewOrderError('');
    setShowNewOrder(true);
  };

  const closeNewOrder = () => {
    if (submittingNewOrder) return;
    setShowNewOrder(false);
    setNewOrderError('');
    setSuggestionError('');
  };

  const handleCreateOrder = async (event: React.FormEvent) => {
    event.preventDefault();
    const quantity = Number(newQuantity);
    if (
      !newFacilityId ||
      !newMedicineId ||
      !newSupplier.trim() ||
      !Number.isFinite(quantity) ||
      quantity <= 0
    ) {
      setNewOrderError('Select facility, medicine, supplier, and enter a quantity greater than zero.');
      return;
    }
    setSubmittingNewOrder(true);
    setNewOrderError('');
    try {
      await api.createPurchaseOrder({
        facility_id: newFacilityId,
        medicine_id: newMedicineId,
        supplier_name: newSupplier.trim(),
        quantity,
        ...(newExpectedDate ? { expected_delivery_date: newExpectedDate } : {}),
      });
      setShowNewOrder(false);
      setActiveView('list');
      setPage(1);
      setReloadKey((value) => value + 1);
    } catch (err: any) {
      setNewOrderError(err?.message || 'Failed to create purchase order.');
    } finally {
      setSubmittingNewOrder(false);
    }
  };

  const handleChangeDate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedOrder || !changeDateValue) {
      setActionError('Select a new expected delivery date.');
      return;
    }
    setChangingDate(true);
    setActionError('');
    try {
      const updated = await api.changePurchaseOrderExpectedDate(selectedOrder.id, changeDateValue);
      setSelectedOrder(updated);
      setShowChangeDate(false);
      setReloadKey((value) => value + 1);
    } catch (err: any) {
      setActionError(err?.message || 'Failed to change expected delivery date.');
    } finally {
      setChangingDate(false);
    }
  };

  const openReceiveForm = (order: PurchaseOrder) => {
    const firstItem = order.items[0];
    setReceiveOpen(true);
    setReceiveItemId(firstItem?.id || '');
    setReceiveQty(firstItem ? String(Number(firstItem.remaining_quantity)) : '');
    setReceiveDate(inputDate(new Date()));
    setReceiveBatchNumber('');
    setReceiveExpiryDate('');
    setReceiveKey(generateClientRequestKey());
    setReceiveError('');
    setReceiveSending(false);
  };

  const closeReceiveForm = () => {
    if (receiveSending) return;
    setReceiveOpen(false);
    setReceiveKey('');
    setReceiveError('');
    setReceiveQty('');
    setReceiveBatchNumber('');
    setReceiveExpiryDate('');
    setReceiveItemId('');
  };

  const handleReceive = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedOrder || receiveSending) return;
    const quantity = Number(receiveQty);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      setReceiveError('Receipt quantity must be greater than zero.');
      return;
    }
    if (!receiveBatchNumber.trim() || !receiveExpiryDate) {
      setReceiveError('Batch number and expiry date are required for receipts.');
      return;
    }
    if (receiveExpiryDate < inputDate(new Date())) {
      setReceiveError('Expiry date cannot be in the past.');
      return;
    }
    setReceiveSending(true);
    setReceiveError('');
    try {
      const updated = await api.receivePurchaseOrder(selectedOrder.id, {
        quantity,
        received_date: receiveDate || undefined,
        batch_number: receiveBatchNumber.trim(),
        expiry_date: receiveExpiryDate,
        ...(selectedOrder.items.length > 1 ? { item_id: receiveItemId || undefined } : {}),
        client_request_key: receiveKey,
      });
      setSelectedOrder(updated);
      setReceiveOpen(false);
      setReceiveKey('');
      setReceiveSending(false);
      setReloadKey((value) => value + 1);
    } catch (err: any) {
      setReceiveError(err?.message || 'Failed to record receipt.');
      setReceiveSending(false);
    }
  };

  const handleCancelOrder = async () => {
    if (!selectedOrder || cancelSending) return;
    setCancelSending(true);
    setActionError('');
    try {
      const updated = await api.cancelPurchaseOrder(selectedOrder.id, cancelReason);
      setSelectedOrder(updated);
      setCancelDialogOpen(false);
      setCancelReason('');
      setReloadKey((value) => value + 1);
    } catch (err: any) {
      setActionError(err?.message || 'Failed to cancel purchase order.');
    } finally {
      setCancelSending(false);
    }
  };

  const handleCloseShort = async () => {
    if (!selectedOrder || closeShortSending) return;
    setCloseShortSending(true);
    setActionError('');
    try {
      const updated = await api.closeShortPurchaseOrder(selectedOrder.id);
      setSelectedOrder(updated);
      setCloseShortDialogOpen(false);
      setReloadKey((value) => value + 1);
    } catch (err: any) {
      setActionError(err?.message || 'Failed to close purchase order short.');
    } finally {
      setCloseShortSending(false);
    }
  };

  const renderOrderDetail = (order: PurchaseOrder) => {
    const isOpen = OPEN_STATUSES.includes(order.status);
    const canReceive =
      isOpen && order.items.some((item) => Number(item.remaining_quantity) > 0) &&
      (canManage || (officer && user?.facility_id === order.facility_id));
    const canChangeDate = isOpen && canManage;
    const canCancel = order.status === 'CONFIRMED' && canManage;
    const canCloseShort = order.status === 'PARTIALLY_RECEIVED' && canManage;

    return (
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={closeDetail}
              className="p-2 rounded-lg bg-white border border-slate-200 text-slate-700 hover:bg-slate-100"
              aria-label="Back to orders"
            >
              <ArrowLeft className="w-4 h-4" />
            </button>
            <div>
              <h2 className="text-2xl font-bold text-slate-900">Order {order.reference_number}</h2>
              <p className="text-xs text-slate-500 mt-1">
                {getFacilityName(order.facility_id)} · {order.supplier_name || 'Unspecified supplier'}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {getStatusBadge(order.status)}
            {overdueBadge(order)}
          </div>
        </div>

        {actionError && (
          <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
            {actionError}
          </p>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
          <div className="p-4 rounded-xl bg-white border border-slate-200">
            <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">Supplier</div>
            <div className="mt-1 text-sm font-semibold text-slate-900">{order.supplier_name || 'Unspecified'}</div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-slate-200">
            <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">Facility</div>
            <div className="mt-1 text-sm font-semibold text-slate-900 flex items-center gap-1.5">
              <Building2 className="w-3.5 h-3.5 text-slate-500" />
              {getFacilityName(order.facility_id)}
            </div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-slate-200">
            <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">Expected delivery</div>
            <div className="mt-1 text-sm font-semibold text-slate-900">{order.expected_delivery_date}</div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-slate-200">
            <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">Order date</div>
            <div className="mt-1 text-sm font-semibold text-slate-900">{order.order_date || '—'}</div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canReceive && (
            <button
              type="button"
              onClick={() => openReceiveForm(order)}
              disabled={receiveOpen}
              className="px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold inline-flex items-center gap-1.5 shadow-sm disabled:opacity-50"
            >
              <CheckCircle2 className="w-3.5 h-3.5" />
              Receive stock
            </button>
          )}
          {canChangeDate && (
            <button
              type="button"
              onClick={() => {
                setShowChangeDate(true);
                setChangeDateValue(order.expected_delivery_date);
                setActionError('');
              }}
              disabled={showChangeDate}
              className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold inline-flex items-center gap-1.5 shadow-sm disabled:opacity-50"
            >
              Change date
            </button>
          )}
          {canCloseShort && (
            <button
              type="button"
              onClick={() => {
                setCloseShortDialogOpen(true);
                setActionError('');
              }}
              className="px-3.5 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-xs font-semibold inline-flex items-center gap-1.5 shadow-sm"
            >
              Close short
            </button>
          )}
          {canCancel && (
            <button
              type="button"
              onClick={() => {
                setCancelDialogOpen(true);
                setCancelReason('');
                setActionError('');
              }}
              className="px-3.5 py-2 rounded-lg bg-slate-100 hover:bg-red-50 text-red-700 border border-slate-200 hover:border-red-500/50 text-xs font-semibold inline-flex items-center gap-1.5"
            >
              <XCircle className="w-3.5 h-3.5" />
              Cancel order
            </button>
          )}
        </div>

        {showChangeDate && canChangeDate && (
          <form
            aria-label="Change expected date form"
            onSubmit={handleChangeDate}
            className="p-4 rounded-xl bg-white border border-slate-200 flex flex-wrap items-end gap-3"
          >
            <div>
              <label htmlFor="new-expected-date" className="block text-xs font-semibold text-slate-700 mb-1">
                New expected date
              </label>
              <input
                id="new-expected-date"
                aria-label="New expected date"
                type="date"
                value={changeDateValue}
                onChange={(event) => setChangeDateValue(event.target.value)}
                className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
              />
            </div>
            <button
              type="submit"
              disabled={changingDate}
              className="px-3.5 py-2 rounded-lg bg-indigo-600 text-white text-xs font-semibold disabled:opacity-50"
            >
              {changingDate ? 'Saving...' : 'Save date'}
            </button>
            <button
              type="button"
              onClick={() => setShowChangeDate(false)}
              className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold"
            >
              Cancel date change
            </button>
          </form>
        )}

        {receiveOpen && canReceive && (
          <form
            aria-label="Receive stock form"
            onSubmit={handleReceive}
            noValidate
            className="p-4 rounded-xl bg-white border border-slate-200 space-y-4"
          >
            <div>
              <h3 className="text-sm font-bold text-slate-900">Receive purchase order stock</h3>
              <p className="text-xs text-slate-500 mt-1">
                Recording a receipt adds the quantity to the facility inventory ledger.
              </p>
            </div>
            {receiveError && (
              <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
                {receiveError}
              </p>
            )}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {order.items.length > 1 && (
                <div>
                  <label htmlFor="receive-item" className="block text-xs font-semibold text-slate-700 mb-1">
                    Receive item
                  </label>
                  <select
                    id="receive-item"
                    aria-label="Receive item"
                    value={receiveItemId}
                    onChange={(event) => {
                      setReceiveItemId(event.target.value);
                      const item = order.items.find((candidate) => candidate.id === event.target.value);
                      if (item) setReceiveQty(String(Number(item.remaining_quantity)));
                    }}
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  >
                    {order.items.map((item) => (
                      <option key={item.id} value={item.id}>
                        {getMedicineName(item.medicine_id)} ({metricText(item.remaining_quantity)} remaining)
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <div>
                <label htmlFor="receive-quantity" className="block text-xs font-semibold text-slate-700 mb-1">
                  Received quantity
                </label>
                <input
                  id="receive-quantity"
                  aria-label="Received quantity"
                  type="number"
                  min={1}
                  value={receiveQty}
                  onChange={(event) => setReceiveQty(event.target.value)}
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="receive-date" className="block text-xs font-semibold text-slate-700 mb-1">
                  Received date
                </label>
                <input
                  id="receive-date"
                  aria-label="Received date"
                  type="date"
                  value={receiveDate}
                  onChange={(event) => setReceiveDate(event.target.value)}
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="receive-batch-number" className="block text-xs font-semibold text-slate-700 mb-1">
                  Batch number
                </label>
                <input
                  id="receive-batch-number"
                  aria-label="Batch number"
                  type="text"
                  required
                  value={receiveBatchNumber}
                  onChange={(event) => setReceiveBatchNumber(event.target.value)}
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="receive-expiry-date" className="block text-xs font-semibold text-slate-700 mb-1">
                  Expiry date
                </label>
                <input
                  id="receive-expiry-date"
                  aria-label="Expiry date"
                  type="date"
                  required
                  min={inputDate(new Date())}
                  value={receiveExpiryDate}
                  onChange={(event) => setReceiveExpiryDate(event.target.value)}
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                />
              </div>
            </div>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={closeReceiveForm}
                disabled={receiveSending}
                className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold disabled:opacity-50"
              >
                Cancel receipt
              </button>
              <button
                type="submit"
                disabled={receiveSending}
                className="px-3.5 py-2 rounded-lg bg-emerald-600 text-white text-xs font-semibold disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {receiveSending ? 'Recording...' : 'Record receipt'}
              </button>
            </div>
          </form>
        )}

        <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="px-4 py-3 border-b border-slate-200 flex items-center gap-2">
              <Pill className="w-4 h-4 text-blue-700" />
              <h3 className="text-sm font-bold text-slate-900">Order items</h3>
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
                <tr>
                  <th className="py-3 px-4">Medicine</th>
                  <th className="py-3 px-4">Ordered</th>
                  <th className="py-3 px-4">Received</th>
                  <th className="py-3 px-4">Remaining</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {order.items.map((item) => (
                  <tr key={item.id}>
                    <td className="py-3 px-4 font-semibold text-slate-900">{getMedicineName(item.medicine_id)}</td>
                    <td className="py-3 px-4">{metricText(item.quantity_ordered)}</td>
                    <td className="py-3 px-4">{metricText(item.quantity_received)}</td>
                    <td className="py-3 px-4 font-semibold text-indigo-700">{metricText(item.remaining_quantity)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="px-4 py-3 border-b border-slate-200 flex items-center gap-2">
              <ClipboardList className="w-4 h-4 text-emerald-700" />
              <h3 className="text-sm font-bold text-slate-900">Receipts</h3>
            </div>
            {order.receipts.length === 0 ? (
              <p className="p-6 text-center text-xs text-slate-500">No receipts recorded yet.</p>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
                  <tr>
                    <th className="py-3 px-4">Received date</th>
                    <th className="py-3 px-4">Quantity</th>
                    <th className="py-3 px-4">Recorded</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {order.receipts.map((receipt) => (
                    <tr key={receipt.id}>
                      <td className="py-3 px-4 font-semibold text-slate-900">{receipt.received_date}</td>
                      <td className="py-3 px-4">{metricText(receipt.quantity)}</td>
                      <td className="py-3 px-4 text-slate-500">
                        {receipt.created_at ? new Date(receipt.created_at).toLocaleString() : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        {cancelDialogOpen && (
          <div className="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4" role="dialog" aria-label="Confirm cancel order">
            <div className="bg-white rounded-xl shadow-2xl p-6 max-w-md w-full space-y-4">
              <div>
                <h3 className="text-lg font-bold text-slate-900">Cancel purchase order?</h3>
                <p className="text-xs text-slate-500 mt-1">
                  This marks {order.reference_number} as cancelled. It cannot be undone.
                </p>
              </div>
              <div>
                <label htmlFor="cancel-reason" className="block text-xs font-semibold text-slate-700 mb-1">
                  Cancellation reason
                </label>
                <input
                  id="cancel-reason"
                  aria-label="Cancellation reason"
                  type="text"
                  value={cancelReason}
                  onChange={(event) => setCancelReason(event.target.value)}
                  placeholder="Optional reason"
                  className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                />
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setCancelDialogOpen(false)}
                  disabled={cancelSending}
                  className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold disabled:opacity-50"
                >
                  Keep order
                </button>
                <button
                  type="button"
                  onClick={handleCancelOrder}
                  disabled={cancelSending}
                  className="px-3.5 py-2 rounded-lg bg-red-600 text-white text-xs font-semibold disabled:opacity-50"
                >
                  {cancelSending ? 'Cancelling...' : 'Confirm cancel'}
                </button>
              </div>
            </div>
          </div>
        )}

        {closeShortDialogOpen && (
          <div className="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4" role="dialog" aria-label="Confirm close short">
            <div className="bg-white rounded-xl shadow-2xl p-6 max-w-md w-full space-y-4">
              <div>
                <h3 className="text-lg font-bold text-slate-900">Close purchase order short?</h3>
                <p className="text-xs text-slate-500 mt-1">
                  This closes {order.reference_number} with the quantity already received. Ordered and
                  received quantities are preserved.
                </p>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setCloseShortDialogOpen(false)}
                  disabled={closeShortSending}
                  className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold disabled:opacity-50"
                >
                  Keep open
                </button>
                <button
                  type="button"
                  onClick={handleCloseShort}
                  disabled={closeShortSending}
                  className="px-3.5 py-2 rounded-lg bg-amber-600 text-white text-xs font-semibold disabled:opacity-50"
                >
                  {closeShortSending ? 'Closing...' : 'Confirm close short'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="p-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Purchase Orders & Incoming Stock</h2>
          <p className="text-xs text-slate-500 mt-1">
            Human-managed ordering, receiving against the inventory ledger, and supplier delivery performance
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canManage && !selectedOrderId && (
            <button
              type="button"
              onClick={openNewOrder}
              className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold inline-flex items-center gap-2 shadow-lg shadow-indigo-900/30"
            >
              <Plus className="w-4 h-4" />
              New order
            </button>
          )}
          <button
            type="button"
            onClick={() => setReloadKey((value) => value + 1)}
            className="p-2 rounded-lg bg-white border border-slate-200 text-slate-700 hover:bg-slate-100"
            aria-label="Refresh orders"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
          <DataBadge type="CONFIRMED" label="DEMO ORDERS" />
        </div>
      </div>

      {refsError && (
        <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
          {refsError}
        </p>
      )}

      {selectedOrderId ? (
        detailLoading ? (
          <div className="p-8 text-center text-slate-500 text-xs">Loading purchase order...</div>
        ) : detailError ? (
          <div className="space-y-3">
            <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
              {detailError}
            </p>
            <button
              type="button"
              onClick={closeDetail}
              className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold"
            >
              Back to orders
            </button>
          </div>
        ) : selectedOrder ? (
          renderOrderDetail(selectedOrder)
        ) : null
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setActiveView('list')}
              className={`px-4 py-2 rounded-lg text-xs font-semibold ${
                activeView === 'list'
                  ? 'bg-indigo-600 text-white shadow-sm'
                  : 'bg-white text-slate-600 border border-slate-200 hover:text-slate-900'
              }`}
            >
              Orders list
            </button>
            <button
              type="button"
              onClick={() => {
                setPerformancePage(1);
                setActiveView('performance');
              }}
              className={`px-4 py-2 rounded-lg text-xs font-semibold ${
                activeView === 'performance'
                  ? 'bg-indigo-600 text-white shadow-sm'
                  : 'bg-white text-slate-600 border border-slate-200 hover:text-slate-900'
              }`}
            >
              Supplier performance
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-3 p-4 rounded-xl bg-white border border-slate-200">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-500">
              <Filter className="w-4 h-4 text-blue-700" />
              <span>Filters:</span>
            </div>
            <select
              aria-label="Status filter"
              value={selectedStatus}
              onChange={(event) => {
                setSelectedStatus(event.target.value);
                setPage(1);
              }}
              className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
            >
              <option value="">All Statuses</option>
              <option value="CONFIRMED">CONFIRMED</option>
              <option value="PARTIALLY_RECEIVED">PARTIALLY RECEIVED</option>
              <option value="RECEIVED">RECEIVED</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
            <input
              aria-label="Supplier filter"
              type="text"
              value={supplierFilter}
              onChange={(event) => {
                setSupplierFilter(event.target.value);
                setPage(1);
              }}
              placeholder="Supplier"
              className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
            />
            <select
              aria-label="Facility filter"
              value={selectedFacility}
              onChange={(event) => {
                setSelectedFacility(event.target.value);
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
              aria-label="Overdue filter"
              value={overdueFilter}
              onChange={(event) => {
                setOverdueFilter(event.target.value);
                setPage(1);
              }}
              className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
            >
              <option value="">All Overdue States</option>
              <option value="true">Overdue only</option>
              <option value="false">Not overdue</option>
            </select>
          </div>

          {activeView === 'list' ? (
            error ? (
              <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
                {error}
              </p>
            ) : isLoading ? (
              <div className="p-8 text-center text-slate-500 text-xs">Loading purchase orders...</div>
            ) : orders.length === 0 ? (
              <div className="p-12 text-center bg-white rounded-xl border border-slate-200">
                <ClipboardList className="w-8 h-8 text-slate-500 mx-auto mb-2" />
                <h4 className="text-sm font-semibold text-slate-700">No Purchase Orders Found</h4>
                <p className="text-xs text-slate-500 mt-1">
                  No purchase orders match the selected filter criteria.
                </p>
              </div>
            ) : (
              <>
                <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
                      <tr>
                        <th className="py-3 px-4">Reference</th>
                        <th className="py-3 px-4">Status</th>
                        <th className="py-3 px-4">Supplier</th>
                        <th className="py-3 px-4">Facility</th>
                        <th className="py-3 px-4">Medicine</th>
                        <th className="py-3 px-4">Expected delivery</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {orders.map((order) => (
                        <tr key={order.id} className="hover:bg-slate-100/40 transition-colors">
                          <td className="py-3 px-4">
                            <button
                              type="button"
                              onClick={() => openOrder(order.id)}
                              aria-label={`View order ${order.reference_number}`}
                              className="font-semibold text-indigo-700 hover:underline"
                            >
                              {order.reference_number}
                            </button>
                          </td>
                          <td className="py-3 px-4">
                            <div className="flex flex-col items-start gap-1">
                              {getStatusBadge(order.status)}
                              {overdueBadge(order)}
                            </div>
                          </td>
                          <td className="py-3 px-4 text-slate-700">{order.supplier_name || 'Unspecified'}</td>
                          <td className="py-3 px-4 text-slate-700">
                            <div className="flex items-center gap-1.5">
                              <Building2 className="w-3.5 h-3.5 text-slate-500" />
                              <span>{getFacilityName(order.facility_id)}</span>
                            </div>
                          </td>
                          <td className="py-3 px-4 text-slate-700">
                            <div className="flex items-center gap-1.5">
                              <Pill className="w-3.5 h-3.5 text-blue-700" />
                              <span>
                                {order.items[0] ? getMedicineName(order.items[0].medicine_id) : '—'}
                              </span>
                            </div>
                          </td>
                          <td className="py-3 px-4 text-slate-500">{order.expected_delivery_date}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="flex items-center justify-between text-xs text-slate-600">
                  <span>
                    Page {pagination.page} of {pagination.total_pages} ({pagination.total} orders)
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
            )
          ) : performanceError ? (
            <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
              {performanceError}
            </p>
          ) : performanceLoading ? (
            <div className="p-8 text-center text-slate-500 text-xs">Loading supplier performance...</div>
          ) : performanceRows.length === 0 ? (
            <div className="p-12 text-center bg-white rounded-xl border border-slate-200 text-xs text-slate-500">
              No supplier performance data found for the selected facility.
            </div>
          ) : (
            <>
              <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
                    <tr>
                      <th className="py-3 px-4">Supplier</th>
                      <th className="py-3 px-4">Orders</th>
                      <th className="py-3 px-4">Fill rate</th>
                      <th className="py-3 px-4">Mean days</th>
                      <th className="py-3 px-4">Final delivery on time</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {performanceRows.map((row) => (
                      <tr key={row.supplier_name}>
                        <td className="py-3 px-4 font-semibold text-slate-900">{row.supplier_name}</td>
                        <td className="py-3 px-4">{row.closed_order_count}</td>
                        <td className="py-3 px-4">{metricText(row.fill_rate)}</td>
                        <td className="py-3 px-4">{metricText(row.mean_days_to_final_receipt)}</td>
                        <td className="py-3 px-4">{metricText(row.completed_by_expected_date_share)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {performanceTotalPages > 1 && (
                <div className="flex items-center justify-end gap-2 text-xs text-slate-600">
                  <span>
                    Page {performancePage} of {performanceTotalPages}
                  </span>
                  <button
                    type="button"
                    onClick={() => setPerformancePage((value) => Math.max(1, value - 1))}
                    disabled={performancePage <= 1}
                    className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-semibold disabled:opacity-50"
                  >
                    Previous page
                  </button>
                  <button
                    type="button"
                    onClick={() => setPerformancePage((value) => value + 1)}
                    disabled={performancePage >= performanceTotalPages}
                    className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-semibold disabled:opacity-50"
                  >
                    Next page
                  </button>
                </div>
              )}
            </>
          )}
        </>
      )}

      {showNewOrder && (
        <div className="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4" role="dialog" aria-label="New order">
          <div className="bg-white rounded-xl shadow-2xl p-6 max-w-2xl w-full max-h-[90vh] overflow-y-auto space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-lg font-bold text-slate-900">New order</h3>
                <p className="text-xs text-slate-500 mt-1">
                  Choose a facility and medicine to load the suggested order quantity.
                </p>
              </div>
              <button
                type="button"
                onClick={closeNewOrder}
                disabled={submittingNewOrder}
                className="text-slate-600 text-xl"
                aria-label="Close new order"
              >
                ×
              </button>
            </div>

            {newOrderError && (
              <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
                {newOrderError}
              </p>
            )}

            <form onSubmit={handleCreateOrder} className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="order-facility" className="block text-xs font-semibold text-slate-700 mb-1">
                    Facility
                  </label>
                  <select
                    id="order-facility"
                    aria-label="Order facility"
                    value={newFacilityId}
                    onChange={(event) => {
                      setNewFacilityId(event.target.value);
                      setSuggestionError('');
                    }}
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  >
                    <option value="">Select facility</option>
                    {facilities.map((facility) => (
                      <option key={facility.id} value={facility.id}>
                        {facility.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="order-medicine" className="block text-xs font-semibold text-slate-700 mb-1">
                    Medicine
                  </label>
                  <select
                    id="order-medicine"
                    aria-label="Order medicine"
                    value={newMedicineId}
                    onChange={(event) => {
                      setNewMedicineId(event.target.value);
                      setSuggestionError('');
                    }}
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  >
                    <option value="">Select medicine</option>
                    {medicines.map((medicine) => (
                      <option key={medicine.id} value={medicine.id}>
                        {medicineLabel(medicine)}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {(suggestionLoading || suggestionError || suggestion) && (
                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3 text-xs">
                  {suggestionLoading ? (
                    <p role="status" className="text-slate-500">
                      Loading suggested quantity...
                    </p>
                  ) : suggestionError ? (
                    <p role="alert" className="p-3 rounded-lg bg-amber-50 text-amber-800 border border-amber-200">
                      {suggestionError}
                    </p>
                  ) : suggestion ? (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <p className="text-sm font-bold text-indigo-800">
                            {`Suggested quantity: ${Number(suggestion.suggested_quantity)} units`}
                          </p>
                          <p className="text-[11px] text-slate-500 mt-1">
                            {`Forecast run ${suggestion.forecast_run_id}`}
                          </p>
                        </div>
                        <DataBadge type="DERIVED" label="DERIVED SUGGESTION" />
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1.5 text-slate-700">
                        <p>{`Lead time: ${suggestion.lead_time_days} days`}</p>
                        <p>{`Review period: ${suggestion.review_period_days} days`}</p>
                        <p>{`Planning horizon: ${suggestion.planning_horizon_days} days`}</p>
                        <p>{`Forecast days available: ${suggestion.forecast_days_available}`}</p>
                        <p>{`Forecast days used: ${suggestion.forecast_days_used}`}</p>
                        <p>{`Average daily demand: ${metricText(suggestion.average_daily_demand)}`}</p>
                        <p>{`Forecast demand: ${metricText(suggestion.forecast_demand)}`}</p>
                        <p>{`Demand over planning period: ${metricText(suggestion.demand_over_planning_period)}`}</p>
                        <p>{`Safety stock: ${metricText(suggestion.safety_stock)}`}</p>
                        <p>{`Inventory on hand: ${metricText(suggestion.inventory_on_hand)}`}</p>
                        <p>{`Open order remaining: ${metricText(suggestion.open_order_remaining)}`}</p>
                        <p>{`Incoming transfers: ${metricText(suggestion.incoming_transfers)}`}</p>
                        <p>{`Reserved transfers: ${metricText(suggestion.reserved_transfers)}`}</p>
                      </div>
                      {suggestion.used_average_daily_demand && (
                        <p className="text-[11px] text-slate-500">
                          Short forecast extended using the daily average over the planning period.
                        </p>
                      )}
                    </>
                  ) : null}
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div>
                  <label htmlFor="order-supplier" className="block text-xs font-semibold text-slate-700 mb-1">
                    Supplier
                  </label>
                  <input
                    id="order-supplier"
                    aria-label="Supplier"
                    type="text"
                    list="supplier-suggestions"
                    value={newSupplier}
                    onChange={(event) => setNewSupplier(event.target.value)}
                    placeholder="Start typing a supplier name"
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  />
                  <datalist id="supplier-suggestions">
                    {supplierNames.map((name) => (
                      <option key={name} value={name} />
                    ))}
                  </datalist>
                </div>
                <div>
                  <label htmlFor="order-quantity" className="block text-xs font-semibold text-slate-700 mb-1">
                    Quantity
                  </label>
                  <input
                    id="order-quantity"
                    aria-label="Quantity"
                    type="number"
                    min={1}
                    value={newQuantity}
                    onChange={(event) => setNewQuantity(event.target.value)}
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="order-expected-date" className="block text-xs font-semibold text-slate-700 mb-1">
                    Expected delivery date
                  </label>
                  <input
                    id="order-expected-date"
                    aria-label="Expected delivery date"
                    type="date"
                    value={newExpectedDate}
                    onChange={(event) => setNewExpectedDate(event.target.value)}
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  />
                </div>
              </div>

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={closeNewOrder}
                  disabled={submittingNewOrder}
                  className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submittingNewOrder}
                  className="px-3.5 py-2 rounded-lg bg-indigo-600 text-white text-xs font-semibold disabled:opacity-50"
                >
                  {submittingNewOrder ? 'Creating...' : 'Create order'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
