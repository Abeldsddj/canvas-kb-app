/** 演示用的合成内容，全部虚构，不来自任何真实学校或课程。 */

export interface WeekContent {
  /** 主题 */
  topic: string
  /** 课件文件名里的英文主题 */
  english: string
  /** 这一周想回答的问题 */
  question: string
  /** 要点与解释 */
  points: [name: string, meaning: string][]
  example: string
  terms: [term: string, meaning: string][]
  pitfall: string
  /** 老师强调的一句，与英文原话 */
  stress: [text: string, quote: string]
  /** 课上留意 */
  listen: string
}

const week = (
  topic: string, english: string, question: string, points: WeekContent['points'], example: string,
  terms: WeekContent['terms'], pitfall: string, stress: WeekContent['stress'], listen: string,
): WeekContent => ({ topic, english, question, points, example, terms, pitfall, stress, listen })

export interface CourseContent {
  code: string
  name: string
  /** 期末复习主线 */
  line: string[]
  /** 不属于某一周的文件，按 Canvas 模块 */
  modules: [name: string, files: string[]][]
  weeks: WeekContent[]
}

export const COURSES: CourseContent[] = [
  {
    code: 'CS101',
    name: '数据结构与算法',
    line: [
      '**快慢之争贯穿全课（W01、W02）**：先用大 O 说清增长方式，再看有序数组怎么把查找降到 O(log n)。',
      '**有序的代价（W02、W03）**：数组查得快、插得慢，链表正好相反，先看题目更常查还是更常改。',
      '**递归是后半学期的地基（W04）**：先写基本情况，再写递归步骤，后面的树和图都靠它。',
      '**答题规范**：先交代 n 代表什么，再画图，最后写复杂度。',
    ],
    modules: [
      ['课程须知', ['Course Outline.pdf', 'Lab Rules and Submission Guide.pdf']],
      ['作业说明', ['Assignment 1 Brief.pdf', 'Assignment 2 Brief.pdf', 'bst_starter.zip']],
      ['考试资料', ['Sample Final Exam.pdf', 'Formula Sheet.pdf']],
    ],
    weeks: [
      week('算法效率', 'Big-O Notation',
        '同一个问题有好几种写法，怎么不跑代码就比出快慢？这周学会数步数，再用大 O 记号写出步数随输入规模增长的方式。',
        [
          ['增长方式比绝对时间重要（Growth Rate）', '机器快慢只改变常数；n 变大以后，决定差距的是 O(n) 还是 O(n²)。'],
          ['只留增长最快的一项（Dominant Term）', '3n² + 20n + 100 → O(n²)，系数和低次项都去掉。'],
          ['两层循环不一定是平方（Nested Loops）', '先看内层跑几次。内层固定 10 次时，总共 10n 步，仍是 O(n)。'],
        ],
        '在没排序的名单里找人，人数翻倍，最坏要看的次数也翻倍，这就是线性增长。',
        [
          ['Time Complexity', '时间复杂度，步数随输入规模增长的方式'],
          ['Worst Case', '最坏情况，本课默认按它来分析'],
          ['Constant Factor', '常数因子，大 O 里会被省略'],
        ],
        '把大 O 当成精确的运行时间。它只说增长方式，不说几秒。', ['写复杂度时，先交代 n 代表什么', 'always tell me what n is'], '为什么两台快慢不同的电脑，可以用同一个大 O 来评价？'),
      week('数组与二分查找', 'Arrays & Binary Search',
        '名单排好序以后，怎么用十几次比较从几千人里找出一个人？这周看有序带来的好处，也看维持有序要付的代价。',
        [
          ['数组按位置取值是一步到位（Random Access）', '内存连续，地址可以直接算出来，所以是 O(1)。'],
          ['二分查找每次丢掉一半（Binary Search）', '前提是数据有序；1000 个元素最多比较 10 次，O(log n)。'],
          ['中间插入要搬家（Shifting）', '后面的元素都要挪一格，所以插入是 O(n)。'],
        ],
        '猜 1 到 100 之间的数，每次猜中间，最多 7 次一定猜中。',
        [
          ['Sorted Array', '有序数组，二分查找的前提'],
          ['Binary Search', '二分查找，每次排除一半'],
          ['Index', '下标，从 0 开始'],
        ],
        '边界更新写成 `low = mid`，区间不再缩小，程序停不下来。', ['动手前先确认数据有没有排序', 'binary search on unsorted data is just wrong'], '二分查找这么快，为什么不把所有数据都排好序？'),
      week('链表', 'Linked Lists',
        '数组在中间插入要搬走一大片。链表换了一种连法，插入只改两根指针，代价是不能再按位置直接跳过去。',
        [
          ['节点里存着下一个在哪（Node & Pointer）', '数据不必挨在一起，靠指针串成一条线。'],
          ['已知位置时，插入是 O(1)（Insertion）', '先接新节点的 `next`，再改前一个节点的 `next`，顺序不能反。'],
          ['查找只能从头走（Traversal）', '没有下标可用，最坏要走完全部节点，O(n)。'],
        ],
        '寻宝游戏里每张纸条只写着下一张在哪，丢了一张，后面的就都找不到了。',
        [
          ['Node', '节点，存数据和指向下一个的指针'],
          ['Head', '头指针，丢了它就丢了整条链'],
          ['Singly Linked List', '单链表，只能往一个方向走'],
        ],
        '先改了前一个节点的 `next`，后半条链就再也找不回来。', ['写链表题先画图，再写代码', 'draw the boxes and arrows first'], '插入明明是 O(1)，为什么实际用起来常常还是 O(n)？'),
      week('栈、队列与递归', 'Stacks, Queues & Recursion',
        '函数一层层调用自己，电脑怎么记得回到哪里？答案就是栈。这周从两种排队规则讲起，最后落到递归。',
        [
          ['栈是后进先出（LIFO）', 'push 和 pop 都只动栈顶，都是 O(1)。'],
          ['队列是先进先出（FIFO）', '从队尾进、队头出，适合按到达顺序处理的任务。'],
          ['递归靠调用栈记住位置（Call Stack）', '每次调用压入一层；没有基本情况就会一直压，直到栈溢出。'],
        ],
        '浏览器的后退按钮是栈，打印机的任务列表是队列。',
        [
          ['Base Case', '基本情况，递归停下来的条件'],
          ['Call Stack', '调用栈，记录每层函数回到哪里'],
          ['Stack Overflow', '栈溢出，层数太深、空间用完'],
        ],
        '只写了递归步骤，漏掉基本情况。', ['先写基本情况，再写递归步骤', 'write the base case before anything else'], '任何递归都能改写成循环吗？改写时少不了什么？'),
      week('二叉搜索树', 'Binary Search Trees',
        '',
        [
          ['左边全部更小，右边全部更大（Binary Search Tree）', '规则管的是整棵子树，不只是直接相连的孩子。'],
          ['快慢由高度决定（Height）', '平衡时查找是 O(log n)，退化成斜线时是 O(n)。'],
          ['删除分三种情况（Deletion）', '有两个孩子时，用右子树的最小值顶上。'],
        ],
        '',
        [
          ['Binary Search Tree', '二叉搜索树'],
        ],
        '检查合法性只比较父子，会漏掉整棵子树的错误。', ['要能画出最坏情况的树', 'you should be able to draw the worst case'], ''),
    ],
  },
  {
    code: 'ECON202',
    name: '中级微观经济学',
    line: [
      '**一切从两条曲线开始（W01、W03）**：先判断哪条曲线动，再用弹性判断动多少。',
      '**边际是全课的主线（W02、W04）**：消费者比较 MRS 与价格比，厂商比较边际成本与收益，想法完全一样。',
      '**答题规范**：先画图，再标出变化方向，最后写结论。',
    ],
    modules: [
      ['课程须知', ['Course Outline.pdf', 'Graphing Guide.pdf']],
      ['习题', ['Problem Set 1.pdf', 'Problem Set 2.pdf', 'Problem Set 3.pdf']],
      ['期中考试', ['Midterm Practice Questions.pdf']],
    ],
    weeks: [
      week('供给与需求', 'Supply & Demand',
        '一场大雨过后菜价涨了，是买的人多了，还是卖的人少了？这周用两条曲线把原因分开。',
        [
          ['沿着曲线动，和整条曲线动，是两回事（Movement vs Shift）', '价格变化让人沿曲线移动；收入、偏好和成本变化才让曲线平移。'],
          ['均衡是没有人想再改价的点（Equilibrium）', '需求量等于供给量，Qd = Qs。'],
          ['价格上限低于均衡才有用（Price Ceiling）', '低于均衡价会造成短缺，高于均衡价则不起作用。'],
        ],
        '演唱会门票定得太低，黄牛价就会冒出来，短缺换了一种方式出现。',
        [
          ['Equilibrium Price', '均衡价格'],
          ['Shortage', '短缺，需求量大于供给量'],
          ['Surplus', '过剩，供给量大于需求量'],
        ],
        '把需求量增加说成需求增加。', ['答题先说清是哪条曲线动、往哪边动', 'tell me which curve shifts first'], '两条曲线同时移动时，价格和数量哪个能确定？'),
      week('消费者选择', 'Consumer Choice',
        '预算有限，怎么买最划算？这周把喜好和预算画在一张图里，找出刚好碰到的那一点。',
        [
          ['预算线的斜率是相对价格（Budget Line）', '斜率 = −Px/Py，表示多买一件 X 要放弃几件 Y。'],
          ['无差异曲线说的是喜好（Indifference Curve）', '同一条线上的组合一样满意，越往外越满意。'],
          ['最优点是两条线相切（Optimal Choice）', 'MRS = Px/Py，愿意换的比例等于市场换的比例。'],
        ],
        '食堂一荤一素的钱只能加一个菜时，你更想要哪个，就是在比较边际效用。',
        [
          ['Marginal Utility', '边际效用，多买一件带来的满足'],
          ['Marginal Rate of Substitution', '边际替代率，愿意用几件 Y 换一件 X'],
          ['Budget Constraint', '预算约束'],
        ],
        '两种商品一起涨价一倍时，以为斜率会变，其实预算线只是平移。', ['先画预算线，再画无差异曲线', 'budget line first, always'], '收入翻倍、价格也翻倍，你的选择会变吗？'),
      week('需求价格弹性', 'Price Elasticity',
        '奶茶涨价三块，总收入是多了还是少了？这取决于顾客有多敏感，也就是弹性。',
        [
          ['弹性比的是百分比（Elasticity）', 'Ed = %ΔQ ÷ %ΔP，用百分比才能比较不同的商品。'],
          ['富有弹性时，涨价反而少收钱（Elastic）', '|Ed| > 1，数量跌得比价格涨得多。'],
          ['替代品越多，弹性越大（Substitutes）', '时间越长、占预算越大，弹性通常也越大。'],
        ],
        '每天要吃的药涨价还得买，电影票涨价就改看视频了。',
        [
          ['Elastic', '富有弹性，|Ed| > 1'],
          ['Inelastic', '缺乏弹性，|Ed| < 1'],
          ['Total Revenue', '总收入，TR = P × Q'],
        ],
        '以为直线需求曲线上弹性处处一样，其实只有斜率处处一样。', ['算百分比要用中点法', 'use the midpoint method unless I say otherwise'], '政府想多收税，该选弹性大还是弹性小的商品？'),
      week('生产与成本', 'Production & Costs',
        '多雇一个人，产量为什么越加越少？这周从生产讲到成本，解释成本曲线为什么是 U 形。',
        [
          ['边际产量递减（Diminishing Returns）', '其他投入不变，只加人，每多一个人带来的产量迟早会变少。'],
          ['边际成本是多做一件的成本（Marginal Cost）', 'MC = ΔTC ÷ ΔQ，先降后升。'],
          ['边际成本穿过平均成本的最低点（MC = ATC）', '新的一件比平均便宜就拉低平均，更贵就拉高平均。'],
        ],
        '小厨房里站两个人很顺手，站五个人就开始互相挡路。',
        [
          ['Fixed Cost', '固定成本，不随产量变化'],
          ['Variable Cost', '可变成本，随产量变化'],
          ['Average Total Cost', '平均总成本，ATC = TC ÷ Q'],
        ],
        '把已经付掉、收不回来的钱算进新的决定里。', ['四条成本曲线要会默画', 'you should be able to sketch all four curves'], '固定成本涨了，边际成本会不会变？'),
      week('完全竞争市场', 'Perfect Competition',
        '一家小菜摊没法自己定价，那它还能决定什么？它只能决定卖多少，以及要不要开门。',
        [
          ['单个卖家只能接受市场价（Price Taker）', '对它来说，边际收益等于价格，MR = P。'],
          ['做到边际成本等于价格为止（Profit Maximisation）', 'P > MC 时多做一件还赚，P < MC 时就该停下。'],
          ['亏钱也可能继续开门（Shutdown Rule）', '短期只要 P ≥ AVC，收入就能盖住可变成本，关门反而亏更多。'],
        ],
        '淡季的海边旅馆亏着也开，因为房租反正要付，开门至少能赚回一部分。',
        [
          ['Price Taker', '价格接受者'],
          ['Shutdown Point', '停业点，P = AVC 的最低点'],
          ['Normal Profit', '正常利润，经济利润为零'],
        ],
        '把短期停业和长期退出当成一件事：前者看 AVC，后者看 ATC。', ['判断要不要停业，先比较价格和 AVC', 'compare price with average variable cost first'], '长期来看，为什么经济利润会回到零？'),
    ],
  },
  {
    code: 'STAT105',
    name: '统计学导论',
    line: [
      '**从描述到推断（W01、W03）**：先会概括手里的数据，再问换一批人结果会变多少。',
      '**概率是中间的桥（W02、W03）**：抽样分布说到底是样本均值的概率分布。',
      '**答题规范**：先检查条件，再套公式，最后用一句话解释。',
    ],
    modules: [
      ['课程须知', ['Course Outline.pdf', 'R Setup Guide.pdf']],
      ['数据与项目', ['Project Brief.pdf', 'campus_survey.csv']],
      ['考试资料', ['Sample Final Exam.pdf', 'Formula Sheet.pdf', 'Normal Table.pdf']],
    ],
    weeks: [
      week('描述统计', 'Descriptive Statistics',
        '一百个人的成绩摆在面前，怎么用两三个数字说清楚？这周学会看中心，也看分散程度。',
        [
          ['均值会被极端值拉走（Mean vs Median）', '数据偏斜时，中位数更能代表大多数人。'],
          ['标准差说的是离中心有多远（Standard Deviation）', '单位和原始数据相同，比方差好解释。'],
          ['先看图，再算数（Histogram）', '形状、中心、分散、异常值，四样都看一遍。'],
        ],
        '一位富豪走进小餐馆，全店的平均收入猛涨，中位数几乎没动。',
        [
          ['Median', '中位数，排序后正中间的值'],
          ['Interquartile Range', '四分位距，IQR = Q3 − Q1'],
          ['Outlier', '异常值'],
        ],
        '算样本标准差时除以 n，应该除以 n − 1。', ['描述分布要说全四样', 'shape, centre, spread, outliers'], '什么时候宁可用中位数，也不用均值？'),
      week('条件概率', 'Conditional Probability',
        '检测结果是阳性，真的得病的可能性有多大？答案常常比直觉小得多。',
        [
          ['条件概率先缩小范围（Conditional Probability）', 'P(A|B) = P(A and B) ÷ P(B)。'],
          ['独立是互不影响（Independence）', 'P(A|B) = P(A) 时，两件事独立。'],
          ['顺序反过来，数字就不同（Bayes’ Rule）', 'P(阳性|患病) 和 P(患病|阳性) 不是一回事。'],
        ],
        '一千人里只有一个病人时，就算检测很准，阳性里多数也是虚惊。',
        [
          ['Independent Events', '独立事件'],
          ['Mutually Exclusive', '互斥，不能同时发生'],
          ['Base Rate', '基础比率'],
        ],
        '把互斥当成独立。两件都可能发生的事一旦互斥，就一定不独立。', ['题目说 given，就先圈出条件', 'circle the word given'], '为什么病越罕见，阳性结果越要打个问号？'),
      week('抽样分布', 'Sampling Distributions',
        '换一批人来问，平均数就会变。它会变多少？这周研究的就是样本均值自己的分布。',
        [
          ['样本均值也有分布（Sampling Distribution）', '中心就是总体均值，人越多越集中。'],
          ['标准误随人数变小（Standard Error）', 'SE = σ ÷ √n，人数变成 4 倍，误差减半。'],
          ['样本够大就近似正态（Central Limit Theorem）', '原始数据不对称也成立，常用的经验是 n ≥ 30。'],
        ],
        '尝一勺汤就知道咸淡，前提是先搅匀；锅有多大倒不要紧。',
        [
          ['Standard Error', '标准误，统计量的标准差'],
          ['Central Limit Theorem', '中心极限定理'],
          ['Parameter', '参数，总体的真实数字'],
        ],
        '把标准差和标准误混用：一个说人与人，一个说样本与样本。', ['说正态之前，先检查条件', 'check the conditions, then say normal'], '数据本身很歪，为什么均值的分布还能接近正态？'),
      week('置信区间', 'Confidence Intervals',
        '只问了几百人，凭什么敢说全校的情况？这周把“大概有多准”写成一个区间。',
        [
          ['区间 = 估计 ± 误差范围（Margin of Error）', 'x̄ ± 1.96 × SE，对应 95% 的把握。'],
          ['95% 说的是方法（Confidence Level）', '反复抽样时，大约 95% 的区间会包住真实值。'],
          ['想更准就多问人（Sample Size）', '误差范围减半，人数要变成 4 倍。'],
        ],
        '撒网捕鱼，网做得好，一百次里大约九十五次能罩住鱼。',
        [
          ['Point Estimate', '点估计，用一个数来猜'],
          ['Critical Value', '临界值，95% 时约为 1.96'],
          ['Margin of Error', '误差范围'],
        ],
        '说成“真实值有 95% 的概率在这个区间里”。', ['解释区间要带上单位和总体', 'a sentence with context, not just numbers'], '把握从 95% 提到 99%，区间会变宽还是变窄？'),
    ],
  },
  {
    code: 'MGMT301',
    name: '组织行为与管理',
    line: [
      '**人为什么愿意做（W02–W04）**：需要、期望、公平和目标，分别解释动力的来源、判断和方向。',
      '**一群人怎么一起做（W05–W07）**：团队阶段、沟通和决策偏差常在同一个案例里出现。',
      '**谁来带、靠什么带（W08、W09）**：领导风格说的是方式，权力来源说的是凭什么。',
      '**组织怎么改（W10–W12）**：结构和文化决定改变的阻力，变革模型给出步骤。',
      '**答题规范**：理论 → 案例证据 → 建议，三步都要有。',
    ],
    modules: [
      ['课程须知', ['Course Outline.pdf', 'Referencing Guide.pdf']],
      ['案例', ['Case A - Northwind Cafe.pdf', 'Case B - Harbour Logistics.pdf']],
      ['期末考试', ['Revision Slides.pptx', 'Sample Exam.pdf']],
    ],
    weeks: [
      week('管理者在做什么', 'Managerial Roles',
        '管理者的一天常被切成很碎的小段。这周从真实的工作内容出发，看管理到底在管什么。',
        [
          ['三类角色（Mintzberg’s Roles）', '人际（Interpersonal）、信息（Informational）、决策（Decisional）。'],
          ['效率和效果不同（Efficiency vs Effectiveness）', '前者是把事做省，后者是做对的事。'],
          ['层级不同，技能重心不同（Katz’s Skills）', '越往上，概念技能（Conceptual）越重要。'],
        ],
        '餐厅店长一上午排班、安抚客人、改菜单，三类角色都用上了。',
        [
          ['Interpersonal Role', '人际角色'],
          ['Informational Role', '信息角色'],
          ['Decisional Role', '决策角色'],
        ],
        '把角色当成职位，其实一个人会同时扮演好几种。', ['用案例里的行为证明角色', 'point to the behaviour, not the title'], '技术最强的人，为什么不一定能当好主管？'),
      week('需要与动机', 'Needs & Motivation',
        '加薪之后大家只高兴了一个月。钱到底能不能激励人？',
        [
          ['需要有层次（Maslow’s Hierarchy）', '低层大致满足后，高层才更有推动力；它的实证支持并不强。'],
          ['不满意的反面不是满意（Two-Factor Theory）', '保健因素（Hygiene）消除不满，激励因素（Motivators）才带来投入。'],
          ['内在动机更持久（Self-Determination Theory）', '自主、胜任、归属三样缺一不可。'],
        ],
        '免费零食取消时人人抱怨，有零食时却没人因此更努力。',
        [
          ['Hygiene Factors', '保健因素，如薪资和环境'],
          ['Motivators', '激励因素，如成就和成长'],
          ['Intrinsic Motivation', '内在动机'],
        ],
        '把薪资直接归为激励因素。', ['评价理论要讲证据强弱', 'how strong is the evidence'], '给本来就爱做的事发奖金，会发生什么？'),
      week('期望与公平', 'Expectancy & Equity',
        '同样的奖金，有人更拼，有人反而泄气。差别在他们相不相信，以及跟谁比。',
        [
          ['努力要能换来结果（Expectancy Theory）', 'Motivation = Expectancy × Instrumentality × Valence，一项为零就全为零。'],
          ['人会和别人比（Equity Theory）', '比的是付出与所得的比例，不是所得本身。'],
          ['过程公平也算数（Procedural Justice）', '结果不理想，但过程透明时，人更容易接受。'],
        ],
        '两位同学拿了一样的分，知道对方只熬了一晚，心情就变了。',
        [
          ['Expectancy', '期望，努力能否带来表现'],
          ['Instrumentality', '工具性，表现能否带来回报'],
          ['Valence', '效价，回报对我值不值'],
        ],
        '把三项加起来，其实是相乘。', ['分析时三个环节逐个检查', 'find the broken link'], '公开所有人的薪资，会更公平还是更糟？'),
      week('目标设定', 'Goal Setting',
        '“尽力就好”和“周五前完成三份访谈”，哪句话更有用？',
        [
          ['具体而有难度的目标更有效（Goal-Setting Theory）', '前提是本人认同，并且能得到反馈。'],
          ['复杂任务先设学习目标（Learning Goals）', '还不会做时，只盯结果反而更差。'],
          ['目标会带来副作用（Goal Misuse）', '只考核一个数字，其他事就没人管了。'],
        ],
        '客服只考核通话时长，结果电话都被匆匆挂断。',
        [
          ['Goal Commitment', '目标承诺'],
          ['Feedback', '反馈'],
          ['SMART Goals', '具体、可衡量、可达成、相关、有期限'],
        ],
        '把难度越高越好当成结论，忘了认同和能力两个前提。', ['提建议时要说明怎么反馈', 'a goal without feedback is a wish'], '学习目标和业绩目标，新员工该先给哪一个？'),
      week('团队形成', 'Team Development',
        '临时凑起来的小组，为什么第二周总会吵一架？这其实是正常的一步。',
        [
          ['团队有阶段（Tuckman’s Stages）', 'Forming → Storming → Norming → Performing。'],
          ['人越多，个人出力越少（Social Loafing）', '让每个人的贡献看得见，可以减轻。'],
          ['敢说话的团队学得快（Psychological Safety）', '承认错误不会被惩罚，问题才会早点露出来。'],
        ],
        '小组作业里总有人消失，先把分工写在同一张表上，情况就好很多。',
        [
          ['Storming', '磨合期，冲突最多'],
          ['Social Loafing', '社会惰化'],
          ['Psychological Safety', '心理安全感'],
        ],
        '以为四个阶段只会往前走，换人后可能退回前一阶段。', ['小组报告里要写你们处在哪个阶段', 'be honest about your storming'], '没有冲突的小组，一定更好吗？'),
      week('沟通', 'Communication',
        '话已经说了，对方为什么还是做错？说出口和听明白之间，隔着好几层。',
        [
          ['信息每传一层都会走样（Noise）', '编码、渠道、解码，每一步都可能出错。'],
          ['渠道要配得上内容（Media Richness）', '事情越复杂、越敏感，越该当面谈。'],
          ['倾听要有回应（Active Listening）', '复述对方的意思，再问有没有听错。'],
        ],
        '用一条短信通知裁员，内容没错，渠道错了。',
        [
          ['Encoding', '编码，把想法变成语言'],
          ['Media Richness', '媒介丰富度'],
          ['Active Listening', '积极倾听'],
        ],
        '把沟通不畅全怪到渠道上，忽略双方掌握的背景不同。', ['先分析受众，再选渠道', 'who is listening'], '什么事情适合写邮件，而不是开会？'),
      week('决策偏差', 'Decision Biases',
        '聪明人为什么也会集体做出糟糕的决定？这周看几种最常见的思维捷径。',
        [
          ['第一个数字会拖住你（Anchoring）', '后面的判断都会不自觉地向它靠拢。'],
          ['只找支持自己的证据（Confirmation Bias）', '主动去问什么情况下我是错的。'],
          ['越投越多，因为舍不得（Escalation of Commitment）', '沉没成本（Sunk Cost）不该影响下一步。'],
        ],
        '原价一千的外套打五折，看起来划算，其实你本来没打算买。',
        [
          ['Bounded Rationality', '有限理性'],
          ['Anchoring', '锚定效应'],
          ['Groupthink', '群体思维'],
        ],
        '只会列偏差的名字，没说它怎么影响了这个决定。', ['每个偏差配一句案例证据', 'name it, show it, fix it'], '怎么设计会议，才能让反对意见说得出口？'),
      week('领导风格', 'Leadership',
        '同一位主管，在这个组很受欢迎，换个组就不灵了。领导有没有万能的做法？',
        [
          ['没有万能风格（Situational Leadership）', '下属的能力和意愿不同，方式也要跟着变。'],
          ['变革型靠愿景（Transformational）', '激发、示范、关心个人、鼓励思考。'],
          ['交易型靠交换（Transactional）', '讲清目标和奖惩；两种可以同时用。'],
        ],
        '带新手要手把手，带老手还这样做，对方就想走了。',
        [
          ['Transformational Leadership', '变革型领导'],
          ['Transactional Leadership', '交易型领导'],
          ['Leader–Member Exchange', '领导与成员的关系质量'],
        ],
        '把变革型说成好的、交易型说成坏的。', ['判断风格要看情境', 'it depends, now tell me on what'], '危机当前，还该不该征求大家的意见？'),
      week('权力与影响', 'Power & Influence',
        '没有头衔的人，为什么有时说话更管用？',
        [
          ['权力有五种来源（Bases of Power）', '法定、奖赏、强制、专家、感召。'],
          ['依赖产生权力（Dependency）', '越重要、越稀缺、越难替代，权力越大。'],
          ['不同来源效果不同（Commitment vs Compliance）', '专家和感召带来认同，强制只换来服从。'],
        ],
        '全公司只有一个人会修那台老机器，他说几点来就几点来。',
        [
          ['Legitimate Power', '法定权，来自职位'],
          ['Expert Power', '专家权，来自知识'],
          ['Referent Power', '感召权，来自认同'],
        ],
        '把权力等同于职位高低。', ['分析权力先找依赖关系', 'follow the dependency'], '怎样在没有职权时推动一件事？'),
      week('组织结构', 'Organisational Structure',
        '公司从十个人长到一千人，原来的做法为什么突然不灵了？',
        [
          ['分工之后就需要协调（Differentiation & Integration）', '分得越细，越要有人把结果拼起来。'],
          ['职能制专业，事业部制灵活（Functional vs Divisional）', '前者效率高，后者离市场近。'],
          ['结构要配合环境（Mechanistic vs Organic）', '环境稳定适合机械式，变化快适合有机式。'],
        ],
        '社团五个人时喊一声就行，五十个人时不分组就乱套了。',
        [
          ['Span of Control', '管理幅度'],
          ['Centralisation', '集权程度'],
          ['Matrix Structure', '矩阵制，一人两个上级'],
        ],
        '只画了结构图，没说它为什么适合这个环境。', ['结构题一定要联系战略', 'structure follows strategy'], '矩阵制让人有两个老板，为什么还有公司用？'),
      week('组织文化', 'Organisational Culture',
        '墙上写着“开放”，会议上却没人敢说话。真正的文化藏在哪里？',
        [
          ['文化有三层（Schein’s Model）', '表象（Artefacts）、宣称的价值观（Espoused Values）、深层假设（Assumptions）。'],
          ['看人实际怎么做（Enacted Values）', '谁被提拔、谁被批评，最能说明问题。'],
          ['强文化有两面（Strong Culture）', '行动一致，也可能听不进不同意见。'],
        ],
        '口号写着顾客第一，考核却只看成本，员工很快就懂该听哪个。',
        [
          ['Artefacts', '表象，看得见的东西'],
          ['Espoused Values', '宣称的价值观'],
          ['Socialisation', '新人融入的过程'],
        ],
        '拿公司口号当作文化的证据。', ['证据要来自行为', 'show me what they actually do'], '两家公司合并后，文化冲突为什么最难解决？'),
      week('变革管理', 'Managing Change',
        '新系统上线了，大家还是偷偷用旧表格。这周讲怎么让改变真正留下来，也把前面几周的理论串在一起。',
        [
          ['变革分三步（Lewin’s Model）', 'Unfreeze → Change → Refreeze，先让人觉得不改不行。'],
          ['抵触是有信息的（Resistance to Change）', '背后常是怕失去、不信任或没听懂，对症处理才有用。'],
          ['要有早期的小成果（Kotter’s 8 Steps）', '先让人看见好处，再把新做法写进制度。'],
        ],
        '食堂改成扫码点餐，头一周派人站在旁边教，投诉比直接上线少得多。',
        [
          ['Unfreeze', '解冻，打破现状'],
          ['Change Agent', '变革推动者'],
          ['Refreeze', '再冻结，把新做法固定下来'],
        ],
        '把抵触都当成员工不配合，跳过了找原因这一步。', ['期末案例会要求连用两个以上的理论', 'at least two theories, properly linked'], '第三步做得太早，会发生什么？'),
    ],
  },
]
