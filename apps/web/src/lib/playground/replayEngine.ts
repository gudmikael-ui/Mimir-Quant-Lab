import type { OHLCBar, Position, PerpOrder, PlaygroundTrade, ExitReason } from "@/types";
import {
  computeLiquidationPrice,
  computeUnrealizedPnl,
  computeFees,
  computeRequiredMargin,
} from "./liquidation";

export interface EngineState {
  positions: Position[];
  orders: PerpOrder[];
  balance: number;
}

export interface EngineUpdate {
  positions: Position[];
  orders: PerpOrder[];
  balance: number;
  closedTrades: PlaygroundTrade[];
}

interface CloseCtx {
  reason: ExitReason;
  price: number;
}

function openingCost(order: PerpOrder): number {
  return computeRequiredMargin(order.size, order.leverage) + computeFees(order.size);
}

/** Balance includes open collateral. Pending entry orders reserve margin and entry fees. */
export function freeMargin(state: EngineState): number {
  const openMargin = state.positions.reduce((sum, position) => sum + position.margin, 0);
  const pendingMargin = state.orders.reduce((sum, order) =>
    order.status === "pending" && !order.reduceOnly ? sum + openingCost(order) : sum, 0);
  return Math.max(0, state.balance - openMargin - pendingMargin);
}

export function canQueueOrder(state: EngineState, order: PerpOrder): boolean {
  if (order.status !== "pending" || !isValidOrder(order)) return false;
  if (order.reduceOnly) {
    return state.positions.some((position) => position.side !== order.side);
  }
  return freeMargin(state) >= openingCost(order);
}

function isValidOrder(order: PerpOrder): boolean {
  return Number.isFinite(order.size) && order.size > 0
    && Number.isFinite(order.leverage) && order.leverage >= 1 && order.leverage <= 20
    && (order.type === "market" || isPositivePrice(order.limitPrice))
    && (order.takeProfit == null || isPositivePrice(order.takeProfit))
    && (order.stopLoss == null || isPositivePrice(order.stopLoss));
}

function isPositivePrice(price: number | undefined): price is number {
  return typeof price === "number" && Number.isFinite(price) && price > 0;
}

/**
 * Match market orders before touched limits. Within each group, use queue order.
 * Open collateral stays in balance and is deducted when testing buying power.
 */
export function processBar(state: EngineState, bar: OHLCBar, barIdx: number): EngineUpdate {
  let { balance } = state;
  const positions = [...state.positions];
  let orders = state.orders;
  function updateOrder(index: number, order: PerpOrder, status: PerpOrder["status"]) {
    if (orders === state.orders) orders = [...orders];
    orders[index] = { ...order, status };
  }
  const closedTrades: PlaygroundTrade[] = [];
  const barTime = Number(bar.time);
  let openMargin = positions.reduce((sum, position) => sum + position.margin, 0);

  for (const type of ["market", "limit"] as const) {
    for (const [index, order] of orders.entries()) {
      if (order.status !== "pending" || order.type !== type) continue;
      if (!isValidOrder(order)) {
        updateOrder(index, order, "cancelled");
        continue;
      }

      const price = type === "market" ? bar.open : order.limitPrice;
      if (!isPositivePrice(price)) continue;
      if (type === "limit" && !(bar.low <= price && price <= bar.high)) continue;

      if (order.reduceOnly) {
        let remainingSize = order.size;
        // Positions are appended in fill order. Reduce oldest opposing exposure first.
        for (let i = 0; i < positions.length && remainingSize > 0;) {
          const position = positions[i];
          if (position.side === order.side) {
            i++;
            continue;
          }
          const size = Math.min(remainingSize, position.size);
          const settlement = settlePosition(position, { reason: "manual", price }, barTime, size);
          balance += settlement.balanceDelta;
          openMargin -= position.margin - (settlement.remaining?.margin ?? 0);
          closedTrades.push(settlement.trade);
          remainingSize -= size;
          if (settlement.remaining) {
            positions[i] = settlement.remaining;
            i++;
          } else {
            positions.splice(i, 1);
          }
        }
        updateOrder(index, order, remainingSize < order.size ? "filled" : "cancelled");
        continue;
      }

      if (balance - openMargin < openingCost(order)) {
        updateOrder(index, order, "cancelled");
        continue;
      }
      const position = openPositionFromOrder(order, price, barIdx, barTime);
      balance -= computeFees(order.size);
      openMargin += position.margin;
      positions.push(position);
      updateOrder(index, order, "filled");
    }
  }

  const remainingPositions: Position[] = [];
  for (const position of positions) {
    const trigger = checkPositionTriggers(position, bar);
    if (trigger) {
      const settlement = settlePosition(position, trigger, barTime);
      balance += settlement.balanceDelta;
      closedTrades.push(settlement.trade);
    } else {
      const { pnl, pnlPct } = computeUnrealizedPnl(position.side, position.entryPrice, bar.close, position.size);
      remainingPositions.push({ ...position, unrealizedPnl: pnl, unrealizedPnlPct: pnlPct });
    }
  }

  return { positions: remainingPositions, orders, balance, closedTrades };
}

function openPositionFromOrder(
  o: PerpOrder,
  fillPrice: number,
  barIdx: number,
  barTime: number
): Position {
  const liquidationPrice = computeLiquidationPrice(o.side, fillPrice, o.leverage);
  const margin = computeRequiredMargin(o.size, o.leverage);
  return {
    id: `pos-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    side: o.side,
    size: o.size,
    leverage: o.leverage,
    entryPrice: fillPrice,
    margin,
    liquidationPrice,
    takeProfit: o.takeProfit,
    stopLoss: o.stopLoss,
    openedAtBarIdx: barIdx,
    openedAtTime: barTime,
    unrealizedPnl: 0,
    unrealizedPnlPct: 0,
  };
}

function checkPositionTriggers(pos: Position, bar: OHLCBar): CloseCtx | null {
  const isLong = pos.side === "long";
  // Liquidation (check first — most critical)
  if (isLong && bar.low <= pos.liquidationPrice) {
    return { reason: "liquidation", price: pos.liquidationPrice };
  }
  if (!isLong && bar.high >= pos.liquidationPrice) {
    return { reason: "liquidation", price: pos.liquidationPrice };
  }
  // Stop loss (check before TP for worst-case realism)
  if (pos.stopLoss != null) {
    if (isLong && bar.low <= pos.stopLoss) {
      return { reason: "sl", price: pos.stopLoss };
    }
    if (!isLong && bar.high >= pos.stopLoss) {
      return { reason: "sl", price: pos.stopLoss };
    }
  }
  // Take profit
  if (pos.takeProfit != null) {
    if (isLong && bar.high >= pos.takeProfit) {
      return { reason: "tp", price: pos.takeProfit };
    }
    if (!isLong && bar.low <= pos.takeProfit) {
      return { reason: "tp", price: pos.takeProfit };
    }
  }
  return null;
}

function settlePosition(pos: Position, ctx: CloseCtx, barTime: number, size = pos.size) {
  const { pnl } = computeUnrealizedPnl(pos.side, pos.entryPrice, ctx.price, size);
  const exitFee = computeFees(size);
  const margin = pos.margin * (size / pos.size);
  const realizedPnl = ctx.reason === "liquidation" ? -margin : pnl;
  const trade: PlaygroundTrade = {
    id: `trade-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    side: pos.side,
    size,
    leverage: pos.leverage,
    entryPrice: pos.entryPrice,
    exitPrice: ctx.price,
    entryTime: pos.openedAtTime,
    exitTime: barTime,
    pnl: realizedPnl,
    pnlPct: (realizedPnl / size) * 100,
    fees: computeFees(size) + exitFee,
    exitReason: ctx.reason,
  };
  const remainingSize = pos.size - size;
  const remaining = remainingSize > 0 ? {
    ...pos,
    size: remainingSize,
    margin: pos.margin - margin,
    unrealizedPnl: pos.unrealizedPnl * (remainingSize / pos.size),
  } : null;

  // Entry fees already reduced balance. Closing releases the collateral claim.
  return { trade, remaining, balanceDelta: realizedPnl - exitFee };
}

export function closePositionManual(pos: Position, price: number, barTime: number) {
  if (!isPositivePrice(price) || !Number.isFinite(barTime)) return null;
  return settlePosition(pos, { reason: "manual", price }, barTime);
}
