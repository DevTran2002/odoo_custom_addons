# BÁO CÁO PHÂN TÍCH TIỀN KHẢ THI PHASE 2
## NÂNG CẤP PHÂN HỆ QUẢN LÝ HỢP ĐỒNG CỘNG TÁC VIÊN VÀ KÝ SỐ VNPT SMARTCA

- Dự án: Phân hệ Quản lý Hợp đồng Cộng tác viên (th_collaborator)
- Nền tảng: Odoo 16, Python 3.10, PostgreSQL
- Phạm vi: 6 hạng mục nâng cấp Phase 2
- Ngày lập: 27/11/2026

## 1. Mục tiêu và phạm vi nâng cấp

Báo cáo này phân tích tính khả thi về kỹ thuật, nghiệp vụ, hạ tầng và dự kiến thời gian thực hiện cho 6 hạng mục nâng cấp thuộc Phase 2 của phân hệ Quản lý Hợp đồng Cộng tác viên:

1. Quản lý mẫu (template) hợp đồng.
2. Quản lý thông tin CTV theo 4 level; CTV đạt Level 4 được xác định là đủ điều kiện ký hợp đồng.
3. Tạo và quản lý đợt ký cho các CTV đạt Level 4 và đã có mẫu hợp đồng tương ứng; hệ thống tự động trộn dữ liệu vào hợp đồng và chuyển sang quy trình duyệt 3 cấp.
4. Sau khi hợp đồng được duyệt ở cấp thứ 3, hệ thống thực hiện ký số Bên A thông qua tích hợp API ký số của VNPT.
5. Hợp đồng được gửi cho CTV qua đường link riêng; CTV ký bằng ứng dụng VNPT SmartCA để hoàn tất.
6. Quản lý và lưu trữ hợp đồng sau khi ký đủ 2 bên.

## 2. Phần tự phân tích được và các nội dung cần hỏi VNPT

6 hạng mục trên chia thành hai nhóm rõ ràng: phần tự phân tích và làm ngay trên Odoo, và phần phụ thuộc vào tài liệu kết nối của VNPT.

### Nhóm 1: Các phần nghiệp vụ nội bộ (Mục 1, 2, 3 và phần lưu trữ của Mục 6)

Toàn bộ nghiệp vụ ở nhóm này nằm trong phạm vi xử lý nội bộ của Odoo 16, không phụ thuộc hệ thống bên ngoài. Có thể tự phân tích hoàn chỉnh từ nghiệp vụ của công ty, thiết kế bảng dữ liệu, giao diện quản trị đến quy trình duyệt 3 cấp để bắt tay vào làm ngay.

### Nhóm 2: Các phần kết nối VNPT SmartCA (Mục 4, 5 và kiểm tra chữ ký ở Mục 6)

Dựa trên tài liệu công khai trên mạng về dịch vụ VNPT SmartCA (ký số từ xa), có thể tự nghiên cứu và phân tích trước khoảng 70% đến 80% luồng xử lý tổng quát:

- Luồng gọi API chuẩn giữa Odoo và VNPT gồm các bước: lấy thông tin chứng thư số theo số CCCD hoặc mã số thuế, gửi yêu cầu ký, chờ người dùng xác nhận mã PIN trên ứng dụng VNPT SmartCA trên điện thoại, sau đó nhận kết quả qua Webhook hoặc gọi API kiểm tra lại trạng thái giao dịch.
- Cách xử lý file PDF khi có 2 chữ ký nối tiếp (Bên A ký trước, Bên B ký sau) theo chuẩn ký nối tiếp (Incremental Update) để chữ ký sau của CTV không làm hỏng chữ ký trước của công ty.
- Thiết kế giao diện trang ký hợp đồng cho CTV qua link gửi trong email và bảng lưu lịch sử các lần gửi ký.

Tuy nhiên, không thể chỉ dựa vào tài liệu trên mạng để chốt toàn bộ chi tiết kỹ thuật rồi viết code chạy thật ngay. Trước khi làm phần kết nối chính thức, cần làm việc trực tiếp với VNPT để chốt 5 nội dung sau:

1. Gói dịch vụ ký số cho Bên A là HSM Server (ký tự động trên máy chủ theo lô) hay tài khoản SmartCA cá nhân của người đại diện pháp luật. Nếu dùng SmartCA cá nhân, cần hỏi rõ VNPT có hỗ trợ ký một lần cho cả lô hàng chục hợp đồng hay phải bấm xác nhận từng hợp đồng trên điện thoại.
2. Phiên bản API cụ thể được cấp phép, và cách gửi dữ liệu lên VNPT là gửi mã băm (Odoo tự tạo khung chữ ký, băm SHA-256 rồi gửi chuỗi băm) hay gửi cả file PDF kèm tọa độ đặt chữ ký.
3. Cấu trúc chính xác của dữ liệu gửi đi, dữ liệu trả về, cách xác thực API, danh sách mã lỗi và thời gian chờ tối đa (timeout) của một lần ký trên ứng dụng.
4. Cơ chế trả kết quả về hệ thống công ty: CTV xem hợp đồng, nhập số CCCD và bấm nút ký trực tiếp trên hệ thống công ty rồi xác thực trên điện thoại, nên cần chốt với VNPT cách nhận kết quả về lại IP hệ thống (VNPT gọi Webhook về link trên hệ thống công ty hay hệ thống chủ động gọi API hỏi kết quả) và việc khai báo whitelist IP của hệ thống với VNPT (nếu có).
5. Bộ tài khoản thử nghiệm (Sandbox) gồm mã đối tác, mật khẩu kết nối và số CCCD mẫu để chạy thử thực tế luồng ký.

## 3. Đánh giá tiền khả thi theo từng khía cạnh

### 3.1. Khả thi về kỹ thuật

Mức độ khả thi: Cao.

Các Mục 1, 2 và 3 hoàn toàn khả thi khi thực hiện trên nền tảng Odoo 16:

- Quản lý mẫu hợp đồng (Mục 1) làm thuận lợi bằng trình soạn thảo HTML có sẵn của Odoo, kết hợp danh sách các trường trộn dữ liệu cho thông tin CTV, thông tin hợp đồng và vị trí đặt chữ ký hai bên.
- Quản lý hồ sơ CTV 4 level (Mục 2) thực hiện bằng trường trạng thái chia 4 mức, kèm kiểm tra đầy đủ thông tin cá nhân trước khi đạt Level 4 và cho phép tạo hợp đồng.
- Tạo đợt ký, trộn dữ liệu và duyệt 3 cấp (Mục 3) xây dựng được bằng bảng quản lý đợt ký, chức năng tạo hàng loạt cho các CTV đạt Level 4, bảng cấu hình người duyệt theo phòng ban hoặc mẫu hợp đồng và cơ chế nhắc duyệt có sẵn của Odoo.

Các Mục 4, 5 và 6 đáp ứng được trên môi trường Python 3.10 nhờ các thư viện xử lý PDF và chữ ký số như `pyHanko`, `cryptography` và `requests`. Có hai điểm kỹ thuật cần làm kỹ:

- Xác định vị trí đặt chữ ký trên file PDF: khi xuất file PDF từ mẫu HTML qua công cụ `wkhtmltopdf`, các thẻ đánh dấu trong HTML không tự chuyển thành ô chữ ký PDF. Cần đặt từ khóa hoặc ký hiệu neo trong văn bản để thư viện Python đọc lại file PDF, tìm đúng số trang và tọa độ `(x, y)` cho ô chữ ký Bên A và Bên B.
- Ký nối tiếp 2 bên và xử lý lô nhiều hợp đồng: phải dùng cách ký nối tiếp (Incremental Update) khi chèn chữ ký Bên B vào file PDF đã có chữ ký Bên A để không làm lỗi chữ ký đầu. Với mỗi đợt khoảng 80 hợp đồng, việc gọi API sang VNPT cần đẩy vào hàng đợi chạy ngầm (Queue Job hoặc Cron) để không làm treo màn hình và quá thời gian chờ của web.

### 3.2. Khả thi về nghiệp vụ và pháp lý

Mức độ khả thi: Trung bình đến cao (cần đáp ứng 2 điều kiện từ bên ngoài).

Quy trình mới giúp tự động hóa từ khâu lập hợp đồng, duyệt nội bộ 3 cấp đến ký số hai chiều và lưu trữ tập trung. Tuy vậy, việc vận hành thực tế có trơn tru hay không phụ thuộc vào hai điểm ngoài phần mềm:

1. Số lượng CTV đã có tài khoản VNPT SmartCA: để ký được ở Mục 5, CTV bắt buộc phải có tài khoản VNPT SmartCA đã xác thực danh tính (eKYC) và có chứng thư số còn hạn. Cần rà soát trước tỷ lệ CTV đã có SmartCA, đồng thời chuẩn bị hướng dẫn đăng ký nhanh (hoặc dùng gói ký theo lượt của VNPT) cho các CTV chưa có tài khoản để tránh dồn ứ khi gửi hàng loạt.
2. Cách ký của Bên A với lô lớn: thực tế mỗi đợt thường gom khoảng 80 hợp đồng. Nếu Bên A phải mở điện thoại bấm xác nhận mã PIN cho từng hợp đồng một sẽ mất rất nhiều thời gian của lãnh đạo. Nên dùng chữ ký số HSM hoặc gói SmartCA Doanh nghiệp hỗ trợ ký cả lô tự động ngay sau khi duyệt cấp 3.

Về mặt pháp lý, file PDF sau khi đủ cả hai chữ ký cần được hệ thống kiểm tra lại để chắc chắn cả chữ ký Bên A và Bên B đều còn hợp lệ trước khi chốt lưu trữ.

### 3.3. Khả thi về hạ tầng và bảo mật

Mức độ khả thi: Cao (cần cấu hình bổ sung).

Máy chủ Odoo 16 hiện tại đáp ứng đủ nhu cầu lưu trữ file PDF trên ổ đĩa (filestore) và cơ sở dữ liệu PostgreSQL. Để chạy Mục 4 và Mục 5 an toàn trên môi trường thật, cần bổ sung ba cấu hình sau:

- Mở tên miền HTTPS công khai trên IP của hệ thống: máy chủ Odoo chạy trên địa chỉ HTTPS có chứng chỉ SSL hợp lệ để CTV truy cập xem hợp đồng, nhập CCCD, bấm ký trực tiếp và để hệ thống nhận được kết quả từ VNPT (Webhook hoặc gọi API truy vấn).
- Xác thực người mở link ký: đường link gửi trong email cho CTV cần có bước kiểm tra thông tin cá nhân (ví dụ nhập đúng số điện thoại và số CCCD hoặc mã OTP) trước khi cho bấm nút ký, tránh trường hợp lộ link làm người khác gửi lệnh ký nhầm về điện thoại CTV.
- Lưu lịch sử giao dịch ký số: ghi lại đầy đủ mã giao dịch VNPT, số serial chứng thư, thời gian ký và thông báo lỗi (nếu có) để dễ kiểm tra, đối soát khi gặp sự cố mạng.

## 4. Nhận diện rủi ro và phương án kiểm soát

| Mã rủi ro | Mô tả rủi ro | Mức độ ảnh hưởng | Biện pháp kiểm soát |
|---|---|---|---|
| RR-01 | VNPT gửi tài liệu API chính thức và tài khoản Sandbox chậm hơn dự kiến. | Cao | Gửi yêu cầu tới VNPT ngay ngày đầu; làm trước Mục 1, 2, 3 và tạo hàm giả lập API để không bị đứng việc. |
| RR-02 | CTV chưa có tài khoản hoặc chứng thư số VNPT SmartCA khi mở link ký. | Cao | Hệ thống kiểm tra chứng thư số trước khi gọi lệnh ký; nếu chưa có thì báo rõ lý do, hiện hướng dẫn đăng ký SmartCA và báo cho người phụ trách hỗ trợ. |
| RR-03 | Bên A ký lô 80 hợp đồng bị chậm nếu bấm xác nhận từng cái trên app, hoặc gây treo trình duyệt Odoo. | Cao | Ưu tiên dùng HSM hoặc gói ký lô của VNPT; đẩy lệnh gọi API vào hàng đợi chạy ngầm và chia nhỏ từng đợt xử lý. |
| RR-04 | Thông báo kết quả (Webhook) từ VNPT bị mất do rớt mạng hoặc tường lửa chặn. | Trung bình | Cài đặt Cron định kỳ chủ động gọi API sang VNPT để hỏi lại trạng thái cho các hợp đồng đang chờ ký quá lâu. |
| RR-05 | Chữ ký Bên B làm hỏng chữ ký Bên A đã ký trước đó trên cùng file PDF. | Cao | Áp dụng đúng chuẩn ký nối tiếp (Incremental Update) khi chèn chữ ký thứ hai; kiểm tra lại file kết quả trên Adobe Reader. |
| RR-06 | Lộ đường link ký khiến người ngoài bấm gửi lệnh ký làm phiền CTV. | Trung bình | Đặt thời hạn cho đường link, bắt buộc nhập đúng thông tin định danh và giới hạn số lần nhập sai. |

## 5. Kế hoạch dự kiến triển khai (`T + n`)

Kế hoạch dưới đây ước tính cho toàn bộ 6 hạng mục của Phase 2 với giả định các hạng mục đều xây dựng mới trên nền hệ thống quản lý CTV hiện tại.

### Điều kiện giả định

- `T` là ngày bắt đầu chính thức (tính theo ngày làm việc, 1 tuần gồm 5 ngày làm việc).
- Nhân lực dự kiến gồm 1 đến 2 lập trình viên Odoo/Python thực hiện, phối hợp với bộ phận nghiệp vụ trong quá trình chốt yêu cầu, chạy thử UAT và đưa vào vận hành.
- Phía VNPT phản hồi gói dịch vụ, gửi tài liệu API và cấp tài khoản Sandbox trong vòng 7 ngày làm việc của giai đoạn phối hợp.

### Bảng tiến độ chi tiết

| Giai đoạn | Thời điểm | Thời lượng | Nội dung công việc | Sản phẩm đầu ra |
|---|---|---|---|---|
| 1. Nghiên cứu tiền khả thi | `T` đến `T + 3` | 4 ngày | Khảo sát lại quy trình hiện tại, đánh giá khả năng làm kỹ thuật (Odoo 16, xử lý file PDF, ký lô) và điều kiện nghiệp vụ (CTV 4 level, SmartCA cho CTV, HSM/SmartCA cho Bên A), liệt kê rủi ro và chốt phạm vi 6 hạng mục. | Báo cáo phân tích tiền khả thi Phase 2 được duyệt. |
| 2. Phối hợp làm việc với VNPT | `T + 4` đến `T + 10` | 7 ngày | Liên hệ kinh doanh và kỹ thuật VNPT để chốt gói dịch vụ ký số cho Bên A và Bên B; nhận tài liệu API chính thức, thông số kết nối, quy định Webhook và tài khoản chạy thử Sandbox. | Biên bản chốt phương án với VNPT; tài liệu API và tài khoản Sandbox. |
| 3. Phân tích, thiết kế | `T + 11` đến `T + 17` | 7 ngày | Phân tích và thiết kế chi tiết 6 hạng mục: mẫu hợp đồng HTML, hồ sơ CTV 4 level, đợt ký và duyệt 3 cấp, cách lấy tọa độ chữ ký trên file PDF, luồng ký nối tiếp 2 bên, trang ký cho CTV và cơ chế nhận Webhook/hỏi trạng thái. | Tài liệu phân tích nghiệp vụ và thiết kế kỹ thuật. |
| 4. Phát triển | `T + 18` đến `T + 40` | 23 ngày | Làm phần nghiệp vụ nội bộ Mục 1, 2, 3 (12 ngày: mẫu hợp đồng, hồ sơ 4 level, đợt ký, trộn dữ liệu, duyệt 3 cấp, xuất file PDF chuẩn vị trí chữ ký). Làm phần kết nối VNPT và lưu trữ Mục 4, 5, 6 (11 ngày: tự động ký Bên A sau duyệt cấp 3 qua hàng đợi, trang ký CTV qua link và SmartCA, Webhook/Cron hỏi trạng thái, kiểm tra đủ 2 chữ ký, lưu lịch sử và tải ZIP). | Mã nguồn hoàn chỉnh các chức năng Phase 2 trên nhánh phát triển. |
| 5. Kiểm thử Dev | `T + 41` đến `T + 44` | 4 ngày | Chạy thử từng phần và chạy thử toàn quy trình trên môi trường Dev kết nối Sandbox VNPT: kiểm tra đủ 6 mục, mở file PDF kiểm tra 2 chữ ký hợp lệ, thử các lỗi rớt mạng/hết giờ/từ chối ký, chạy thử lô 80 hợp đồng và sửa lỗi. | Báo cáo kiểm thử Dev và bản phần mềm ổn định để bàn giao UAT. |
| 6. Kiểm thử UAT (UAT khách hàng và ký nghiệm thu UAT) | `T + 45` đến `T + 49` | 5 ngày | Đưa bản chạy thử lên UAT để phòng BOF, Pháp chế và Ban Giám đốc kiểm tra theo đúng quy trình thật (bao gồm ký thử trên Sandbox bằng app SmartCA); chỉnh sửa các góp ý nhỏ và ký biên bản nghiệm thu UAT. | Biên bản ký nghiệm thu UAT với các bộ phận sử dụng. |
| 7. Kiểm thử STG | `T + 50` đến `T + 52` | 3 ngày | Cài đặt bản đã nghiệm thu lên môi trường Staging giống hệt Production; kiểm tra tên miền HTTPS công khai, tường lửa nhận Webhook, tốc độ xử lý, phân quyền người dùng và sao lưu dữ liệu. | Báo cáo kiểm thử STG đạt yêu cầu phát hành. |
| 8. Go-live, Cutoff | `T + 53` đến `T + 55` | 3 ngày | Chốt số liệu chuyển đổi (cutoff), đổi sang tài khoản và license Production của VNPT, bật Webhook Production, đưa hệ thống vào chạy thật, theo dõi đợt ký đầu tiên và bàn giao hướng dẫn sử dụng. | Hệ thống Phase 2 chạy chính thức trên Production. |

### Tổng hợp mốc thời gian và các yếu tố có thể làm thay đổi tiến độ

Tổng thời gian dự kiến để hoàn thành cả 8 giai đoạn là **56 ngày làm việc** (khoảng 11 tuần), tương ứng mốc hoàn thành **`T + 55`**.

Thời gian thực tế có thể thay đổi theo hai trường hợp sau:

- Nếu VNPT có sẵn API nhận file PDF và tự xử lý ký nối tiếp 2 bên (không phải tự viết phần chèn chữ ký PAdES trong Odoo ở Giai đoạn 4), thời gian lập trình và kiểm thử Dev có thể giảm khoảng 4 đến 5 ngày, đưa mốc Go-live về khoảng **`T + 50`**.
- Nếu thời gian chờ VNPT ký hợp đồng dịch vụ và cấp tài khoản Sandbox kéo dài hơn 7 ngày làm việc ở Giai đoạn 2, các bước từ Giai đoạn 3 trở đi sẽ lùi lại theo số ngày chờ thực tế, hoặc có thể cho lập trình trước Mục 1, 2, 3 trong lúc chờ VNPT để giữ nguyên mốc kết thúc.

## 6. Kết luận và các việc cần làm ngay

Phương án nâng cấp Phase 2 khả thi về mặt kỹ thuật và giúp tự động hóa toàn bộ quy trình lập, duyệt, ký kết và lưu trữ hợp đồng CTV. Ba mục nội bộ (Mục 1, 2, 3) có thể chủ động phân tích và làm ngay trên Odoo 16; phần cần lưu ý nhất là việc kết nối kỹ thuật và cách vận hành với VNPT SmartCA ở Mục 4 và Mục 5.

Các việc cần làm ngay khi bắt đầu (`T`):

1. Liên hệ VNPT để chốt gói ký số cho Bên A (ưu tiên HSM hoặc SmartCA Doanh nghiệp hỗ trợ ký cả lô) và gói SmartCA áp dụng cho CTV.
2. Đề nghị VNPT gửi tài liệu API mới nhất kèm tài khoản chạy thử Sandbox.
3. Kiểm tra sơ bộ xem có bao nhiêu CTV hiện tại đã có sẵn ứng dụng VNPT SmartCA để chuẩn bị phương án hỗ trợ khi chạy thật.
