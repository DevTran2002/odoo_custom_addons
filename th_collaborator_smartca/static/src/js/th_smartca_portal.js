(function () {
    'use strict';

    /**
     * Khởi tạo quy trình xác thực định danh, chọn chứng thư số và theo dõi ký số CTV.
     */
    function initSmartCAPortal() {
        var rootEl = document.getElementById('smartca_portal_root');
        if (!rootEl) {
            return;
        }
        var token = rootEl.dataset.token || '';
        if (!token || rootEl.dataset.thBound === '1') {
            return;
        }
        rootEl.dataset.thBound = '1';

        var confirmTimeoutSec = parseInt(rootEl.dataset.timeout || '299', 10);
        var errBox = document.getElementById('sc_error_box');
        var stepVerify = document.getElementById('step_verify');
        var stepCert = document.getElementById('step_cert');
        var stepNoCert = document.getElementById('step_no_cert');
        var stepWaiting = document.getElementById('step_waiting');
        var stepDone = document.getElementById('step_done');
        var certSelect = document.getElementById('sc_cert_select');
        var countdownEl = document.getElementById('sc_countdown');
        var docIdEl = document.getElementById('sc_doc_id');

        var encodedToken = encodeURIComponent(token);
        var currentTxId = '';
        var countdownTimer = null;
        var pollTimer = null;
        var isPolling = false;
        var remain = confirmTimeoutSec;

        function showError(msg) {
            errBox.textContent = msg || 'Có lỗi xảy ra.';
            errBox.classList.remove('d-none');
        }

        function clearError() {
            errBox.classList.add('d-none');
            errBox.textContent = '';
        }

        function stopTimers() {
            if (countdownTimer) {
                clearInterval(countdownTimer);
                countdownTimer = null;
            }
            if (pollTimer) {
                clearInterval(pollTimer);
                pollTimer = null;
            }
        }

        function rpcPost(url, params) {
            return fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: params || {}, id: Date.now() })
            }).then(function (r) {
                if (!r.ok) {
                    throw new Error('HTTP_' + r.status);
                }
                return r.json();
            }).then(function (d) {
                return d.result || { ok: false, error: 'Lỗi kết nối máy chủ.' };
            });
        }

        function renderCertOptions(certificates) {
            certSelect.replaceChildren();
            (certificates || []).forEach(function (c) {
                var opt = document.createElement('option');
                opt.value = c.serial_number;
                opt.textContent = (c.subject || c.serial_number) + (c.valid_to ? ' (Hết hạn: ' + c.valid_to + ')' : '');
                certSelect.appendChild(opt);
            });
        }

        function mountVerifiedPdfViewer() {
            var pdfStreamUrl = '/th_collaborator/smartca/pdf/' + encodedToken;
            var pdfUrl = '/web/static/lib/pdfjs/web/viewer.html?file=' + encodeURIComponent(pdfStreamUrl);
            var bodyEl = document.getElementById('smartca_pdf_body');
            if (bodyEl && !bodyEl.querySelector('iframe')) {
                var iframe = document.createElement('iframe');
                iframe.src = pdfUrl;
                iframe.style.width = '100%';
                iframe.style.height = '80vh';
                iframe.style.minHeight = '720px';
                iframe.style.border = 'none';
                iframe.title = 'Xem trước hợp đồng';
                bodyEl.replaceChildren(iframe);
            }
        }

        function pollOnce(isFinalCheck) {
            if (isPolling) {
                return Promise.resolve();
            }
            isPolling = true;
            return rpcPost('/th_collaborator/smartca/poll_status/' + encodedToken, { transaction_id: currentTxId })
                .then(function (res) {
                    if (!res.ok) {
                        stopTimers();
                        stepWaiting.classList.add('d-none');
                        stepVerify.classList.remove('d-none');
                        showError(res.error || 'Phiên xác thực không hợp lệ.');
                        return;
                    }
                    if (res.is_completed || res.tx_state === 'signed') {
                        stopTimers();
                        stepWaiting.classList.add('d-none');
                        stepDone.classList.remove('d-none');
                        setTimeout(function () { window.location.reload(); }, 1500);
                    } else if (res.tx_state === 'rejected' || res.tx_state === 'expired' || res.tx_state === 'failed') {
                        stopTimers();
                        stepWaiting.classList.add('d-none');
                        stepCert.classList.remove('d-none');
                        showError(res.error_message || 'Giao dịch ký số chưa hoàn tất.');
                    } else if (typeof res.remaining_seconds === 'number') {
                        remain = Math.max(0, parseInt(res.remaining_seconds, 10));
                        countdownEl.textContent = remain + 's';
                        if (isFinalCheck && remain <= 0) {
                            stopTimers();
                            stepWaiting.classList.add('d-none');
                            stepCert.classList.remove('d-none');
                            showError('Phiên xác nhận ' + confirmTimeoutSec + ' giây đã hết hạn. Bạn có thể bấm ký lại.');
                        }
                    }
                })
                .catch(function () {
                    if (isFinalCheck) {
                        stopTimers();
                        stepWaiting.classList.add('d-none');
                        stepCert.classList.remove('d-none');
                        showError('Phiên xác nhận ' + confirmTimeoutSec + ' giây đã hết hạn. Bạn có thể bấm ký lại.');
                    }
                })
                .finally(function () {
                    isPolling = false;
                });
        }

        function startWaiting(txId, docId, seconds) {
            currentTxId = txId || '';
            docIdEl.textContent = docId || '';
            stepVerify.classList.add('d-none');
            stepCert.classList.add('d-none');
            stepWaiting.classList.remove('d-none');

            remain = parseInt(seconds || confirmTimeoutSec, 10);
            stopTimers();

            countdownEl.textContent = remain + 's';
            countdownTimer = setInterval(function () {
                remain = Math.max(0, remain - 1);
                countdownEl.textContent = remain + 's';
                if (remain <= 0) {
                    stopTimers();
                    pollOnce(true);
                }
            }, 1000);

            pollTimer = setInterval(function () {
                pollOnce(false);
            }, 5500);
        }

        var btnVerify = document.getElementById('btn_verify_identity');
        if (btnVerify) {
            btnVerify.addEventListener('click', function () {
                clearError();
                btnVerify.disabled = true;
                rpcPost('/th_collaborator/smartca/verify_identity/' + encodedToken, {
                    phone: document.getElementById('sc_phone').value,
                    cccd: document.getElementById('sc_cccd').value
                }).then(function (res) {
                    btnVerify.disabled = false;
                    if (!res.ok) {
                        showError(res.error);
                        return;
                    }
                    if (res.is_completed || res.smartca_disabled) {
                        window.location.reload();
                        return;
                    }
                    mountVerifiedPdfViewer();
                    renderCertOptions(res.certificates);
                    if (res.waiting_tx) {
                        startWaiting(res.waiting_tx.transaction_id, res.waiting_tx.doc_id, res.waiting_tx.remaining_seconds);
                        return;
                    }
                    if (!res.has_cert) {
                        stepVerify.classList.add('d-none');
                        stepNoCert.classList.remove('d-none');
                        if (res.message) {
                            document.getElementById('no_cert_msg').textContent = res.message;
                        }
                        return;
                    }
                    stepVerify.classList.add('d-none');
                    stepCert.classList.remove('d-none');
                }).catch(function () {
                    btnVerify.disabled = false;
                    showError('Không thể kết nối máy chủ để xác thực.');
                });
            });
        }

        var btnSign = document.getElementById('btn_initiate_sign');
        if (btnSign) {
            btnSign.addEventListener('click', function () {
                clearError();
                btnSign.disabled = true;
                rpcPost('/th_collaborator/smartca/initiate_sign/' + encodedToken, {
                    serial_number: certSelect.value
                }).then(function (res) {
                    btnSign.disabled = false;
                    if (!res.ok) {
                        showError(res.error);
                        return;
                    }
                    startWaiting(res.transaction_id, res.doc_id, res.remaining_seconds);
                }).catch(function () {
                    btnSign.disabled = false;
                    showError('Không thể gửi yêu cầu ký số.');
                });
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initSmartCAPortal);
    } else {
        initSmartCAPortal();
    }
})();
