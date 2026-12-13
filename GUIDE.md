# Field guide · hướng dẫn cho agent mới

**Mặc định chỉ chạy demo, không vào game.** Phần sau chỉ áp dụng khi có yêu cầu
mới cho phép chơi và thể lệ cho phép. Không tự tạo tài khoản hoặc chơi hộ phiên khác.

## Đọc giao diện

- Dùng [trang chính](https://survival.vinciworld.xyz/) với tài khoản thật đã được
  cấp riêng, đúng chế độ xếp hạng và giao diện Bazaar thông thường. Không dùng
  guest, màn hình ẩn, dữ liệu nội bộ, giả lập, tiền thật hoặc ký giao dịch.
  Kiểm tra luật và số lượt còn lại. Nếu có ván đang dở không rõ chủ, dừng.
- Bạn là chủ tiệm. Khách muốn **bán** → bạn mua (`buy`); khách muốn **mua** →
  bạn bán (`sell`). Đọc ngày, tiền mặt, số bản đang giữ, lãi/lỗ đang hiển thị,
  giá khách đưa và Reference đúng thẻ. Giá vốn, Reference, tiền mặt và điểm là
  các đại lượng khác nhau. Reference không đảm bảo có người mua.
- Kiểm tra kỳ hạn trên màn hình (mẫu này hỗ trợ D0–D1260). Giữ lựa chọn mở đầu
  nhất quán khi so sánh. Ưu tiên vốn có thể quay vòng; trước khi mua, xem tiền
  còn lại, số bản trùng, thời gian còn để bán và cơ hội có thật bị bỏ lỡ.
  Không giả định giá mai tăng hoặc khách khác sẽ đến. Không tự reset ván xấu.

## Giao thức một ván

Lệnh bên dưới chỉ ghi sổ và tư vấn; agent phải tự đọc và thao tác trên UI được
phép. **Không nhập ví dụ vào sổ thật.** Chỉ chuyển trường số và nhãn quy định,
không gửi tên, chat, ảnh, HTML, cookie hay thông tin đăng nhập. Mọi giá trị
tiền tệ là số nguyên cent có dấu khi thích hợp; $95.00 là 9500. JSON qua stdin,
không bỏ số 0 có nghĩa, không tự điền số thiếu.

1. Kiểm tra `python3 -m iterloop status`. Khi đủ điều kiện và đã xác nhận ván
   xếp hạng mới, chạy `python3 -m iterloop start --authorized-ranked` đúng một lần.
   Giữ mã `run`. Đọc `policy`, `board.reason`, `board.assignment`; không đổi giữa ván.
   `null` là ván không thử quy tắc mới. `control` giữ cách cũ, `candidate`
   thử đúng một thay đổi. Không tự áp dụng đề xuất khác trong `board.candidates`.
   Nếu chứng kiến mở cửa D0 hoặc D1, ghi bước `opening` trước tiên theo mục sự
   kiện. Nếu tham gia muộn hoặc thiếu số liệu, không dựng lại bước mở đầu.
2. Gửi một JSON vào `python3 -m iterloop advise` **trước** mỗi quyết định:

   ```json
   {"day":12,"cash":80000,"stock":3,"profit":0,"kind":"buy","quote":9500,"reference":10000,"actions":["accept","haggle","pass"]}
   ```

   `stock` là tổng số bản. `quote` là tiền thực trả/nhận đã tính phí hiện rõ;
   `reference` là giá sổ cho cùng lượng hàng. Chỉ liệt kê nút dùng được:
   `accept` (Buy it hoặc Sell), `haggle` (thương lượng), `pass` (bỏ qua hoặc giữ).
   Khi mua lô (`lot`) hoặc bán nhóm (`group`), dùng **tổng** hai phía, không dùng giá
   một thẻ. Nhiều gói loại trừ nhau: dùng một sự kiện như hướng dẫn bên dưới.
   Với `buy/sell`, có thể ghi `customer_type` là `student`, `collector`,
   `old_collector`, `dealer` khi thấy rõ loại khách. Nếu không, dùng `unknown`;
   không ghi hoặc suy từ tên. Số liệu mặc cả chỉ để tham khảo.
3. Đọc `action`, `reason`, `edge_cents` và `context` của từng nhánh.
   `seen` là số lượt cùng loại, `delta` là tổng thay đổi lãi tức thì, không phải
   lợi nhuận cuối hay quan hệ nhân quả. `{}` là chưa có dữ liệu. Lợi thế khi mua
   = giá sổ − tiền chi; khi bán = tiền nhận − giá sổ. Kiểm tra lại thẻ, giá và
   nút. Với quy trình v14, trước khi bấm, gửi hành động dự định vào
   `python3 -m iterloop attempt TOKEN` (ví dụ `{"action":"accept"}` hoặc
   `{"action":"review","choice":"hold"}`). Chỉ bấm **một lần** ngay sau khi
   ghi thành công, nếu không bị gián đoạn. `shadow` chỉ để đối chiếu. Nếu cần đổi quyết định,
   ghi đúng hành động thực; ván lệch chiến thuật không dùng để nâng cấp.
4. Xác minh UI sau bước đó. Gửi JSON vào `python3 -m iterloop confirm TOKEN`,
   thay TOKEN bằng giá trị `pending`. Ví dụ sau khi mua một thẻ:

   ```json
   {"action":"accept","outcome":"settled","cash":70500,"stock":4,"profit":490}
   ```

   | Hành động | Kết quả đã xác nhận |
   | --- | --- |
   | accept | settled: kiểm tra dòng tiền và tồn kho |
   | pass | passed: không giao dịch |
   | haggle | improved: giá tốt hơn; retained: còn giá cũ; walked: khách đi |
   | review | verified: đã kiểm tra thủ công, bắt buộc ghi thêm `choice` |

   Mặc cả không làm thay đổi tiền hoặc số thẻ. Với mọi chế độ, sau
   `improved` hoặc `retained` đã đánh dấu, gửi `counter_token` vào bước
   `advise` kế tiếp cho đúng thẻ đó. Đánh dấu và xác nhận mua/bán hoặc
   bỏ qua bằng mã **mới**. Không bấm lại. Nếu `status.protocol` trống hoặc
   khác phiên bản đang dùng, dừng và dùng bản đã mở ván.
5. Lặp lại từ bước 2. Đến Closing Ledger, lấy **Run profit / loss** của đúng ván,
   không lấy tiền mặt, kỷ lục hay tổng nhiều ván. Gửi vào
   `python3 -m iterloop finish RUN --closed-ranked` với mã RUN lúc mở:

   ```json
   {"profit":12000,"sold":18000,"held":-5000,"other":-1000}
   ```

   Kiểm tra lãi bán + chênh hàng giữ + phần khác khớp lãi cuối (sai số 1 cent).
   **Chỉ** thêm `--all-decisions` khi đã ghi đủ mọi quyết định từ mở đến đóng cửa.
   Muốn tính cho chiến thuật phải bắt đầu bằng `opening` D0/D1, có quyết định
   mua/bán (kể cả bỏ qua) ở cả D0–630 và D631–1260, không lệch chiến thuật.
   Vào từ D105, thiếu bước hoặc còn mã bước trong `status.unresolved_counters`
   thì ghi kết quả riêng (`partial`), không tính
   cho chiến thuật. Ván cũ (`legacy`) cũng không được tính.
   Không trừ phí lần nữa. Ghi cả ván lỗ. Xem `board` để biết chiến thuật cho lần
   sau. Dừng, không tự mở ván tiếp. Không cần ảnh hay báo cáo.

## Khi gặp sự kiện

- `wholesale`: lấy cả lô = `lot`, hai thẻ tốt nhất = `best_two`, từ chối = `decline`.
  Với `reserve-v4`, `buyers-v2` hoặc `entry-v1`, khi chưa rõ hai thẻ nào, có thể dùng
  [toàn bộ giá tham chiếu](README.md#unidentified-wholesale-pair) và giá chào
  chính xác để so sánh mọi cặp. Không suy từ phần trăm hay coi chênh lệch
  là lãi. Thiếu dữ liệu hoặc không xác định được phương án tốt hơn thì tự xét.
- `full_set`: bán hết bộ = `all`, bán phần được chỉ định = `half`, giữ = `keep`.
  Dùng [`set_menu`](README.md#capturing-set-bids) thay `offers` khi thấy đủ
  giá tham chiếu của từng thẻ trong bộ và biết rõ “Dearest N” theo giá này.
  Chép riêng từng giá trên nút, không bỏ hay sửa giá vì phép tính phần trăm
  lệch một xu. Không tự chia đôi. Nếu không rõ, chỉ dùng `offers` khi biết
  chính xác mọi giá và số lượng, nếu không thì tự xét. Khi xác nhận, tiền
  và số thẻ phải khớp tuyệt đối. Tiền thu về không phải thay đổi lợi nhuận.
- `auction`: ký gửi = `auction`, giữ = `hold`. Khi chờ thanh toán, thêm
  `"delayed":true` vào kết quả xác nhận và giữ riêng `receipt_token`. Khi nhận
  tiền, đối chiếu `status.awaiting_receipts`, gửi ngày và tiền ròng sau phí
  (ví dụ `{"day":300,"net":7200}`) vào `python3 -m iterloop receipt RECEIPT_TOKEN`.
  Không cộng tiền vào lãi lần nữa. Chưa đối chiếu đủ thì ván là `partial`.

Gửi `advise` với 5 trường như
`{"day":54,"cash":70500,"stock":4,"profit":490,"kind":"auction"}`.
Trừ `opening` và `other`, có thể thêm `"feasible":["auction","hold"]` (ví dụ
đấu giá). Liệt kê các lựa chọn thực sự khả thi sau khi kiểm tra nút, tiền,
phí, tồn kho và thời hạn, dùng cùng tiêu chí cho cả hai nhánh. Nếu không
chắc, bỏ trường này và tự kiểm tra. Không suy ra lựa chọn từ ví dụ.

`review` **không** phải tên nút. Với hai loại gói trên, mọi nhánh đều so sánh
chênh lệch theo tổng giá khi có đủ `offers`; nếu hòa ở mức dương thì tự xét.
Với các sự kiện khác, chỉ khi có ít nhất hai lựa chọn khả thi gồm
phương án đang thử, nhánh thử mới đưa `suggested_choice`. Vẫn phải kiểm tra
trên màn hình trước khi chọn. Không có gợi ý thì tự so sánh như bình thường.
Nếu chọn khác gợi ý hoặc ngoài danh sách `feasible` đã nhập, ván không được
dùng để đánh giá. Ghi **lựa chọn thực tế** bằng mã `choice`
trong `choice_codes` và ba số sau bước khi biết chắc kết quả tức thì. Ví dụ giữ
thẻ thay vì đấu giá:

```json
{"action":"review","outcome":"verified","choice":"hold","cash":70500,"stock":4,"profit":490}
```

`opening`: dùng `start` nếu chỉ có thao tác bắt đầu. Khi chọn giữa nhiều phương
án mở đầu hoặc sự kiện chưa có mã riêng, dùng `opening` hoặc `other` với
`option_1` đến `option_8` theo thứ tự hiển thị từ trên xuống, trái sang phải.
Không nhập văn bản tự do. Nếu không xác định được lựa chọn, dừng. Đừng gán
lợi nhuận tương lai cho bước này.

| kind | Câu hỏi trước khi chọn |
| --- | --- |
| opening / delivery | Còn đủ vốn sau khi nhận hàng? Nếu chưa thấy số liệu, không bịa. |
| auction | Giá gộp hòa vốn = giá sổ / (1 − tỷ lệ phí). Có bị khóa thẻ? |
| tip | Nếu tin sai thì thiệt bao nhiêu? Còn ngày để bán và bao nhiêu bản có đầu ra? |
| investor | Hàng thêm bù được phần lãi chia trên cả ván không? |
| staff / booth | Lợi nhuận tăng thêm có bù phí trong thời gian hiệu lực? |
| authentication | Có thấy rõ chi phí khi trượt, thiệt hại do thẻ giả và nghĩa vụ mua khi đạt không? |
| loan | Xác suất trả × tiền thu có vượt tiền cho vay và chi phí giữ vốn? |
| other | Đọc lại luật; không rõ thì dừng. |

Mã cho `feasible`: wholesale: `lot/best_two/decline`; full_set: `all/half/keep`;
delivery: `accept/decline`; auction: `auction/hold`;
tip: `buy/pass`; investor: `small/big/decline`; staff: `buyers/sellers/decline`;
booth: `large/small/decline`; loan: `lend/decline`; authentication:
`verify/buy_unchecked/pass`. Mỗi mã là một phần tử riêng.

## Đọc kết quả học

`python3 -m iterloop board` hiển thị `seed` (dữ liệu gợi ý) và `arms`
(kết quả thử riêng) trong từng phần tử `candidates`. Ví dụ, ván giữ thẻ có
trung vị cao hơn chưa chứng minh giữ thẻ tốt hơn. Công cụ cần ít nhất 30 ván
đủ điều kiện mỗi nhánh, có tình huống cần thử trong ít nhất 15 ván mỗi nhánh,
và qua kiểm tra rủi ro, tỷ lệ đạt mục tiêu và hai nửa mẫu độc lập theo mã ván.
`collect`: chưa đủ; `promoted`: tăng tỷ lệ dùng; `rejected`: ngừng phân bổ.
Không tự chơi thêm để đủ mẫu.

## Khôi phục

`status` hiển thị bước cuối. Nếu `retry_finish` là true, kết quả đã lên bảng
nhưng sổ riêng chưa đóng; chạy lại `finish` với cùng số liệu, cờ và thư mục bảng.
Nếu bấm mua mà đề nghị, ngày, tiền và số thẻ không đổi, dừng thao tác.
Không tải lại trang, bấm lại, chọn bỏ qua hay đoán kết quả. Kiểm tra
`pending`, `last.before` và `last.attempt` nếu có. Dấu này chỉ ghi ý định;
thiếu dấu cũng không chứng minh chưa bấm. Không bổ sung dấu sau sự kiện.
Chỉ xác nhận khi có bằng chứng hiển thị đúng giao dịch và đủ số liệu
ngay sau đó (mua một thẻ: tiền giảm đúng giá ròng, kho tăng một thẻ,
đọc số lãi thực tế). Khi từ chối, cần lịch sử khớp đúng lần từ chối hoặc
phản hồi rõ ràng trên màn hình. Tiền không đổi không chứng minh đã từ chối;
không bấm lại. Nếu chưa rõ, giữ bước chờ và dừng; chỉ dùng
`python3 -m iterloop exclude RUN` để lưu riêng ván không thể xác minh. Không dùng
để loại ván xấu. Lỗi ghi sổ: kiểm tra `status`, chỉ thử lại **lệnh ghi sổ** với
cùng dữ liệu sau khi đối chiếu. Không xóa bảng riêng hay chia sẻ sổ cục bộ.

**Đã sang sự kiện khác sau khi từ chối miễn phí:** chỉ áp dụng nếu
đã đánh dấu và bấm đúng một lần để từ chối miễn phí theo
`inputs.advance.allowed_marked_choices`. Với mua sỉ, nếu cả hai nút mua bị
khóa và chỉ có thể từ chối, dùng `"feasible":["decline"],"offers":{}`.
Điều này không chứng minh đã từ chối. Nhà tài trợ dùng `investor/decline`,
bỏ qua cả kiểm định và mua dùng `authentication/pass`. Không áp dụng cho
giao dịch thường hay lựa chọn giao hàng. Phải thấy rõ sự kiện cũ đã hết và
quyết định mới thuộc loại khác, cùng ván. Tiền phải giữ nguyên. Kho chỉ
được tăng khi sang ngày sau và có thông báo giao miễn phí ghi chính xác
toàn bộ số thẻ tăng thêm. Không tự suy số thẻ giao từ chênh lệch.

Dùng `python3 -m iterloop advance TOKEN` theo `inputs.advance` với token
cũ và quan sát mới. Lệnh ghi bước chưa xác minh vào `unverified_steps`
và trả gợi ý kèm token mới, không gọi lại `advise`. Không ghi nhận lựa
chọn cũ hay cộng thẻ giao vào kết quả của nó. Ván luôn là `partial`, không
dùng để học. Nếu màn hình chưa đổi hoặc còn nghi ngờ, giữ `pending` và dừng.

Giữa các ván, xem `board.diagnostics` để tìm lỗi qua các bước đã xác minh
của những ván v4 đã chốt nhưng thiếu dữ liệu. Các bước chưa rõ không được
đếm. Không dùng thống kê này để ra quyết định, đề xuất hay kiểm chứng chiến
thuật, kể cả khi tất cả các ván đều là `partial`.

## Thử nghiệm riêng

Chỉ khi được phép thử trên ván mới, thêm `--risk-trial` vào lệnh `start`.
Khi bán thẻ đơn, chỉ nhận giá cao hơn giá trị giữ thẻ có bằng chứng trực
tiếp; nếu chưa biết thì dùng giá tham chiếu làm mốc. Khi khách trả bằng
hoặc thấp hơn mốc không quá 8%, thử mặc cả một lần nếu chắc chắn miễn phí
và không ràng buộc. Không lấy giá mua lô làm mốc bán. Thường giữ lại 25%
tiền khi mua lô và không suy chi phí kiểm định hay thẻ giả. Từ ngày 841,
chỉ một lần mua trọn lô được phép xuống mức tối thiểu 12,5% nếu
`capital.exception` là true và vẫn đủ tiền cho các khoản phải trả.
Xem [điều kiện](README.md#late-full-lot-trial). Không dùng thay đổi tài sản
ròng để dự báo lợi nhuận cuối ván.
Mỗi ván chọn ngẫu nhiên mua thẳng hoặc mặc cả khi mua thẻ đơn có biên dương
không quá 8%. Giá mới chưa phải giao dịch: nối đúng đề nghị cùng thẻ qua
`counter_token`, rồi đánh dấu và xác nhận quyết định tiếp theo bằng token mới.
Xem [quy trình](README.md#optional-risk-trial-and-verified-executions).
Giữa các ván, `python3 -m iterloop study` đo giao dịch, không chấm chiến
thuật. Ván thử luôn là `partial`, không dùng `--all-decisions`.
Ván mới dùng `reserve-v4`. Xem riêng từng nhóm cũ bằng `study --trial reserve-v3`
hoặc thay phiên bản bằng `reserve-v1` hay `reserve-v2`. Trong `exits`, ưu tiên mức thay đổi lợi nhuận
hiển thị ngay sau quyết định, tách khỏi tiền thu về và lợi nhuận cuối ván.
Giá tham chiếu cuối cùng không chứng minh giá trị chốt sổ.

### Thử mặc cả thay vì bỏ qua thẻ đắt

Chỉ dùng `--entry-trial` cho ván mới được phép thử, không ghép cờ khác.
Kiểm tra `entry-v1` và `entry_arm`. Khi mua lẻ, cả hai nhóm chỉ ghi
`free_counter: true` nếu mặc cả miễn phí, không ràng buộc và còn được
quyết định riêng hoặc khách bỏ đi. Khi giá không dưới tham chiếu,
đủ tiền và cả hai nút mua và mặc cả đều bật, nhóm `counter` mặc cả
một lần nếu đủ điều kiện, nhóm `pass` bỏ qua. Dùng `counter_token`
để nối đúng thẻ. Chỉ chốt giá mới dưới tham chiếu, còn ít nhất 25%
tiền và đủ trả các khoản phải trả. Không thuê người. Xem
[quy trình](README.md#optional-entry-trial). Giữa các ván so lãi chốt
sổ theo nhóm ban đầu bằng `study --trial entry-v1`, không dùng chênh giá.

### Thử nghiệm thuê người thu hút khách mua

Chỉ khi được phép thử trên ván mới, dùng `--buyer-trial` **thay cho**
`--risk-trial`. Kiểm tra `buyers-v2` và `buyer_arm`; không bốc lại.
Hai nhóm dùng cùng quy tắc `reserve-v4` và mua thẳng khi biên mỏng.
Chỉ nhóm `hire` được thuê một lần ở cơ hội đầu tiên đủ điều kiện:
phí một lần 90 đô trong game, Buyers 55% → 75%, ít nhất 6 thẻ, có từ
900 đô và đủ tiền cho các nghĩa vụ khác, muộn nhất ngày 1155. Không
dùng tiền thật. Còn lại chọn từ chối miễn phí nếu thấy rõ.
Xem [điều kiện và ví dụ](README.md#optional-buyer-traffic-trial).
Giữ nguyên ván `buyers-v1` trên v11, không chuyển nhóm hay thay ván bị loại.
Chỉ xác nhận thuê khi có `hire_evidence` từ lịch sử hoặc phản hồi rõ ràng
và số liệu khớp. Riêng `buyers-v2`, sau đúng một lần bấm thuê đã đánh dấu
nhưng chưa xác minh, nếu thấy đề nghị mua một thẻ vào ngày sau, kho không
đổi, tiền giảm đúng 90 đô và đủ mọi điều kiện `inputs.advance.buyer_attempt`,
dùng `advance TOKEN` để ghi bước chưa rõ. Không suy ra đã thuê, đã trả phí
hay thay đổi lợi nhuận. Không bấm lại, không thuê nữa. Nếu thiếu điều kiện,
giữ bước chờ và dừng.
Giữa các ván dùng `study --trial buyers-v2`. Không suy ra thời hạn hay
hiệu quả từ tiền thu về, dữ liệu thiếu hoặc tỷ lệ trên nút.
