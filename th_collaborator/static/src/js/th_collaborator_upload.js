(function () {
    'use strict';

    /**
     * Khởi tạo tương tác kéo thả và kiểm tra tệp cho cổng nộp hợp đồng công khai.
     */
    function initUploadForm() {
        var fileInput = document.getElementById('th_contract_files');
        var dropzone = document.getElementById('th_dropzone');
        var promptEl = document.getElementById('th_dropzone_prompt');
        var listEl = document.getElementById('th_file_list');
        var formEl = document.getElementById('th_upload_form');
        var submitBtn = document.getElementById('th_submit_btn');

        if (!dropzone || !fileInput) {
            return;
        }
        if (dropzone.dataset.thBound === '1') {
            return;
        }
        dropzone.dataset.thBound = '1';

        dropzone.addEventListener('click', function (e) {
            if (e.target !== fileInput && e.target.tagName !== 'BUTTON') {
                fileInput.click();
            }
        });

        dropzone.addEventListener('dragover', function (e) {
            e.preventDefault();
            dropzone.classList.add('dragover');
        });

        dropzone.addEventListener('dragleave', function () {
            dropzone.classList.remove('dragover');
        });

        dropzone.addEventListener('drop', function (e) {
            e.preventDefault();
            dropzone.classList.remove('dragover');
            if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                fileInput.files = e.dataTransfer.files;
                updateFileList();
            }
        });

        fileInput.addEventListener('change', updateFileList);

        function updateFileList() {
            if (!fileInput.files || fileInput.files.length === 0) {
                promptEl.classList.remove('d-none');
                listEl.classList.add('d-none');
                listEl.replaceChildren();
                return;
            }
            promptEl.classList.add('d-none');
            listEl.classList.remove('d-none');
            listEl.replaceChildren();

            var headerDiv = document.createElement('div');
            headerDiv.className = 'small text-dark mb-2';
            headerDiv.style.fontWeight = '500';
            headerDiv.textContent = 'Đã chọn ' + fileInput.files.length + ' tệp:';
            listEl.appendChild(headerDiv);

            var ul = document.createElement('ul');
            ul.className = 'list-group list-group-flush small';
            for (var i = 0; i < fileInput.files.length; i++) {
                var f = fileInput.files[i];
                var sizeMb = (f.size / (1024 * 1024)).toFixed(2);

                var li = document.createElement('li');
                li.className = 'list-group-item bg-transparent px-0 py-1 d-flex justify-content-between text-truncate';

                var nameSpan = document.createElement('span');
                nameSpan.className = 'text-truncate me-2';
                nameSpan.textContent = f.name || '';

                var sizeSpan = document.createElement('span');
                sizeSpan.className = 'text-muted flex-shrink-0';
                sizeSpan.textContent = sizeMb + ' MB';

                li.appendChild(nameSpan);
                li.appendChild(sizeSpan);
                ul.appendChild(li);
            }
            listEl.appendChild(ul);

            var clearWrap = document.createElement('div');
            clearWrap.className = 'mt-2 text-center';
            var clearBtn = document.createElement('button');
            clearBtn.type = 'button';
            clearBtn.className = 'btn btn-sm btn-link text-danger p-0';
            clearBtn.id = 'th_clear_files';
            clearBtn.style.fontSize = '0.8rem';
            clearBtn.textContent = 'Chọn lại tệp khác';
            clearBtn.addEventListener('click', function (ev) {
                ev.stopPropagation();
                fileInput.value = '';
                updateFileList();
            });
            clearWrap.appendChild(clearBtn);
            listEl.appendChild(clearWrap);
        }

        if (formEl && submitBtn) {
            formEl.addEventListener('submit', function (ev) {
                if (!fileInput.files || fileInput.files.length === 0) {
                    ev.preventDefault();
                    window.alert('Vui lòng chọn ít nhất 1 file hợp đồng trước khi gửi.');
                    return;
                }
                submitBtn.disabled = true;
                submitBtn.textContent = 'Đang gửi hợp đồng...';
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initUploadForm);
    } else {
        initUploadForm();
    }
})();
