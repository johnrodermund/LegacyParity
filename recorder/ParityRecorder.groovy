// Records what OFBiz does with each purchase scenario. Runs inside OFBiz's own test harness.
// Reads /io/scenarios.json, writes /io/raw.jsonl (one line per action) and /io/reference.json.
package org.apache.ofbiz.order.test

import groovy.json.JsonOutput
import groovy.json.JsonSlurper
import org.apache.ofbiz.base.util.UtilDateTime
import org.apache.ofbiz.base.util.UtilProperties
import org.apache.ofbiz.entity.GenericValue
import org.apache.ofbiz.entity.util.EntityQuery
import org.apache.ofbiz.service.ServiceUtil
import org.apache.ofbiz.testtools.JunitJupiterTest
import org.apache.ofbiz.testtools.JupiterTestHelper
import org.junit.jupiter.api.Test

@JunitJupiterTest
class ParityRecorder implements JupiterTestHelper {

    // Helpers aren't private and none is named "call": both break inside Groovy closures.

    static final String FACILITY = 'WebStoreWarehouse'
    static final String SUPPLIER = 'DemoSupplier'
    static final String COMPANY = 'Company'
    static final File IO = new File('/io')
    // OFBiz's default is 60 seconds, and a cold start can take that long.
    static final int TIMEOUT_SECONDS = 1800
    static final int SLOWEST_REFUSAL_SECONDS = 50

    GenericValue systemUser
    Set<String> seenTransactions = [] as Set

    // The scenario being recorded.
    Map scenario
    String orderId
    String shipmentId

    @Test
    void recordScenarios() {
        systemUser = EntityQuery.use(delegator).from('UserLogin').where(userLoginId: 'system').queryOne()
        assert systemUser
        new File(IO, 'reference.json').text = JsonOutput.toJson(reference())
        File raw = new File(IO, 'raw.jsonl')
        newTransactions() // the ones demo data came with
        new JsonSlurper().parse(new File(IO, 'scenarios.json')).each { Map s ->
            scenario = s
            orderId = null
            shipmentId = null
            s.actions.eachWithIndex { Map action, int index ->
                boolean ok = perform(action)
                raw << JsonOutput.toJson([scenario: s.id, index: index, action: action.do,
                        outcome: ok ? 'ok' : 'refused', state: state(), ledger: newTransactions()]) + '\n'
            }
        }
    }

    // Actions. Each returns whether OFBiz accepted it.

    boolean perform(Map action) {
        Map args = action.args
        switch (action.do) {
            case 'create_order': return createOrder()
            case 'approve_order':
                return runService('changeOrderStatus', [orderId: orderId, statusId: 'ORDER_APPROVED', setItemStatus: 'Y']) != null
            case 'create_shipment': return createShipment()
            case 'receive': return receive(args)
            case 'edit_invoice_item': return editInvoiceItem(args)
            case 'set_invoice_status':
                String invoiceId = invoiceAt(args.invoice)
                return invoiceId && runService('setInvoiceStatus', [invoiceId: invoiceId, statusId: args.status]) != null
            default: throw new IllegalArgumentException("unknown action ${action.do}")
        }
    }

    boolean createOrder() {
        List items = scenario.lines.collect { Map line ->
            GenericValue item = delegator.makeValue('OrderItem', [orderItemSeqId: line.seq, orderItemTypeId: 'PRODUCT_ORDER_ITEM',
                    prodCatalogId: 'DemoCatalog', productId: line.product, quantity: new BigDecimal(line.qty), isPromo: 'N',
                    isModifiedPrice: 'N', statusId: 'ITEM_CREATED'])
            item.unitPrice = new BigDecimal(line.price)
            item.unitListPrice = BigDecimal.ZERO
            return item
        }
        GenericValue group = delegator.makeValue('OrderItemShipGroup', [shipGroupSeqId: '00001', carrierPartyId: 'UPS',
                carrierRoleTypeId: 'CARRIER', shipmentMethodTypeId: 'NEXT_DAY', contactMechId: '9000', facilityId: FACILITY,
                isGift: 'N', maySplit: 'N'])
        List assocs = scenario.lines.collect { Map line ->
            delegator.makeValue('OrderItemShipGroupAssoc', [orderItemSeqId: line.seq, shipGroupSeqId: '00001',
                    quantity: new BigDecimal(line.qty)])
        }
        GenericValue contact = delegator.makeValue('OrderContactMech',
                [contactMechPurposeTypeId: 'SHIPPING_LOCATION', contactMechId: '9000'])
        Map result = runService('storeOrder', [partyId: SUPPLIER, orderTypeId: 'PURCHASE_ORDER', currencyUom: 'USD',
                productStoreId: '9000', orderItems: items, orderContactMechs: [contact], orderItemContactMechs: [],
                orderItemShipGroupInfo: [group] + assocs, orderTerms: [], orderAdjustments: [],
                billToCustomerPartyId: COMPANY, billFromVendorPartyId: SUPPLIER,
                shipFromVendorPartyId: SUPPLIER, supplierAgentPartyId: SUPPLIER])
        orderId = result?.orderId
        return orderId != null
    }

    boolean createShipment() {
        Map result = runService('quickReceivePurchaseOrder', [orderId: orderId, facilityId: FACILITY])
        shipmentId = result?.shipmentIds ? result.shipmentIds[0] : null
        return result != null
    }

    boolean receive(Map args) {
        Map line = scenario.lines.find { it.seq == args.line }
        Map context = [facilityId: FACILITY, productId: line.product, quantityAccepted: new BigDecimal(args.qty),
                quantityRejected: BigDecimal.ZERO, inventoryItemTypeId: 'NON_SERIAL_INV_ITEM',
                datetimeReceived: UtilDateTime.nowTimestamp(), orderId: orderId, orderItemSeqId: line.seq,
                unitCost: new BigDecimal(args.cost), currencyUomId: 'USD', ownerPartyId: COMPANY]
        if (shipmentId) {
            context.shipmentId = shipmentId
        }
        return runService('receiveInventoryProduct', context) != null
    }

    boolean editInvoiceItem(Map args) {
        String invoiceId = invoiceAt(args.invoice)
        List items = invoiceId ? rowsOf('InvoiceItem', [invoiceId: invoiceId]).sort(false) { it.invoiceItemSeqId } : []
        int position = args.item as int
        if (position > items.size()) {
            return false
        }
        return runService('updateInvoiceItem', [invoiceId: invoiceId,
                invoiceItemSeqId: items[position - 1].invoiceItemSeqId, amount: new BigDecimal(args.price)]) != null
    }

    /**
     * The service's result, or null if it returned an error: a business refusal. OFBiz returns its own refusals as
     * errors, so an exception is technical (a script error, a lost transaction) and stops the recording.
     */
    Map runService(String name, Map context) {
        long start = System.nanoTime()
        Map result
        try {
            result = dispatcher.runSync(name, context + [userLogin: systemUser], TIMEOUT_SECONDS, false)
        } catch (Exception e) {
            throw new IllegalStateException("${name} threw, not recorded: ${e.message}" as String, e)
        }
        if (!ServiceUtil.isError(result) && !ServiceUtil.isFailure(result)) {
            return result
        }
        logWarning("${name} refused: ${ServiceUtil.getErrorMessage(result)}" as String)
        // A nested call may still have the default timeout, and a slow machine isn't a business refusal.
        long seconds = (System.nanoTime() - start).intdiv(1_000_000_000L)
        if (seconds >= SLOWEST_REFUSAL_SECONDS) {
            throw new IllegalStateException("${name} was refused after ${seconds} seconds: could be a timeout, not recorded" as String)
        }
        return null
    }

    // Capture.

    List rowsOf(String entity, Map where) {
        return EntityQuery.use(delegator).from(entity).where(where).queryList()
    }

    /** Row fields as strings, so no number passes through a float. Nulls stay null. */
    Map fields(GenericValue row, List<String> names) {
        return names.collectEntries { String name -> [(name): text(row.get(name))] }
    }

    String text(Object value) {
        return value instanceof BigDecimal ? value.toPlainString() : value?.toString()
    }

    /** Oldest first: OFBiz hands out ids in sequence. */
    List<String> byCreation(Collection<String> ids) {
        return ids.unique(false).sort { String a, String b -> a.size() <=> b.size() ?: a <=> b }
    }

    List<String> invoiceIds() {
        return orderId ? byCreation(rowsOf('OrderItemBilling', [orderId: orderId])*.invoiceId) : []
    }

    String invoiceAt(String position) {
        List<String> ids = invoiceIds()
        int n = position as int
        return n <= ids.size() ? ids[n - 1] : null
    }

    Map state() {
        if (!orderId) {
            return [order: null, items: [], shipments: [], receipts: [], inventory: [], invoices: []]
        }
        List receipts = rowsOf('ShipmentReceipt', [orderId: orderId])
        return [
            order: fields(rowsOf('OrderHeader', [orderId: orderId])[0], ['statusId', 'grandTotal']),
            items: rowsOf('OrderItem', [orderId: orderId]).collect {
                fields(it, ['orderItemSeqId', 'quantity', 'unitPrice', 'statusId'])
            },
            shipments: rowsOf('Shipment', [primaryOrderId: orderId]).collect { GenericValue shipment ->
                fields(shipment, ['shipmentId', 'shipmentTypeId', 'statusId']) +
                        [items: rowsOf('ShipmentItem', [shipmentId: shipment.shipmentId]).collect {
                            fields(it, ['shipmentItemSeqId', 'quantity'])
                        }]
            },
            receipts: receipts.collect {
                fields(it, ['receiptId', 'shipmentId', 'orderItemSeqId', 'quantityAccepted', 'quantityRejected'])
            },
            inventory: receipts*.inventoryItemId.findAll().unique().collect { String id ->
                fields(rowsOf('InventoryItem', [inventoryItemId: id])[0], ['inventoryItemId', 'quantityOnHandTotal', 'unitCost'])
            },
            invoices: invoiceIds().collect { String id ->
                fields(rowsOf('Invoice', [invoiceId: id])[0], ['invoiceId', 'invoiceTypeId', 'statusId']) +
                        [items: rowsOf('InvoiceItem', [invoiceId: id]).collect {
                            fields(it, ['invoiceItemSeqId', 'invoiceItemTypeId', 'quantity', 'amount'])
                        }]
            },
        ]
    }

    /** Transactions not returned before, whatever their type. */
    List newTransactions() {
        List rows = rowsOf('AcctgTrans', [:]).findAll { seenTransactions.add(it.acctgTransId) }
        return rows.collect { GenericValue transaction ->
            fields(transaction, ['acctgTransTypeId', 'isPosted']) +
                    [entries: rowsOf('AcctgTransEntry', [acctgTransId: transaction.acctgTransId]).collect {
                        fields(it, ['debitCreditFlag', 'glAccountTypeId', 'glAccountId', 'amount'])
                    }]
        }
    }

    // Settings and status rules the rebuild needs, as loaded.

    Map reference() {
        List prefixes = ['ORDER_', 'ITEM_', 'INVOICE_', 'PURCH_SHIP_']
        List stamps = ['lastUpdatedStamp', 'lastUpdatedTxStamp', 'createdStamp', 'createdTxStamp']
        Properties arithmetic = UtilProperties.getProperties('arithmetic')
        return [
            arithmetic: arithmetic.stringPropertyNames().findAll { String name ->
                ['ledger.', 'invoice.', 'order.'].any { name.startsWith(it) }
            }.collectEntries { String name -> [(name): arithmetic.getProperty(name)] },
            statusValidChange: rowsOf('StatusValidChange', [:]).findAll { GenericValue row ->
                prefixes.any { row.statusId.startsWith(it) }
            }.collect {
                fields(it, ['statusId', 'statusIdTo', 'transitionName', 'conditionExpression'])
            }.sort { [it.statusId, it.statusIdTo].toString() },
            glAccountTypeDefault: rowsOf('GlAccountTypeDefault', [organizationPartyId: COMPANY]).collect {
                fields(it, ['glAccountTypeId', 'glAccountId'])
            }.sort { it.glAccountTypeId },
            invoiceItemType: rowsOf('InvoiceItemType', [:]).findAll { it.defaultGlAccountId }.collect {
                fields(it, ['invoiceItemTypeId', 'defaultGlAccountId'])
            }.sort { it.invoiceItemTypeId },
            invoiceItemTypeGlAccount: rowsOf('InvoiceItemTypeGlAccount', [organizationPartyId: COMPANY]).collect {
                fields(it, ['invoiceItemTypeId', 'glAccountId'])
            }.sort { it.invoiceItemTypeId },
            partyAcctgPreference: rowsOf('PartyAcctgPreference', [partyId: COMPANY]).collect { GenericValue row ->
                fields(row, (row.modelEntity.allFieldNames - stamps))
            },
        ]
    }

}
